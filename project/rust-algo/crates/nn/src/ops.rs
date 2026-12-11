//! CPU tensor ops for the policy/value network. Internally channels-LAST
//! (HWC): the innermost loops run over output channels in contiguous
//! memory, which LLVM auto-vectorizes (AVX/FMA) without unsafe code. The
//! wire format and the public API stay channels-first (CHW); layout
//! transposition happens once at weight-load and once per forward for the
//! input.

pub const H: usize = 28;
pub const W: usize = 28;
pub const HW: usize = H * W;

/// CHW -> HWC transpose.
pub fn to_hwc(chw: &[f32], c: usize, out: &mut [f32]) {
    debug_assert_eq!(chw.len(), c * HW);
    debug_assert_eq!(out.len(), c * HW);
    for ch in 0..c {
        let plane = &chw[ch * HW..(ch + 1) * HW];
        for px in 0..HW {
            out[px * c + ch] = plane[px];
        }
    }
}

/// Transposes conv weights from wire OIHW [c_out, c_in, kh, kw] into
/// [kh, kw, c_in, c_out] so the innermost dimension is c_out.
pub fn conv_weights_to_kkio(oihw: &[f32], c_out: usize, c_in: usize, k: usize) -> Vec<f32> {
    let mut out = vec![0.0f32; oihw.len()];
    for oc in 0..c_out {
        for ic in 0..c_in {
            for ky in 0..k {
                for kx in 0..k {
                    out[((ky * k + kx) * c_in + ic) * c_out + oc] =
                        oihw[((oc * c_in + ic) * k + ky) * k + kx];
                }
            }
        }
    }
    out
}

/// 3x3 same-padding convolution in HWC: input [28, 28, c_in], weights
/// [3, 3, c_in, c_out] (from conv_weights_to_kkio), bias [c_out],
/// output [28, 28, c_out].
///
/// Dispatches to an AVX2+FMA-compiled copy of the same code when the CPU
/// supports it (runtime detection -- the binary stays portable).
pub fn conv3x3_hwc(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32],
    bias: &[f32],
    out: &mut [f32],
) {
    #[cfg(target_arch = "x86_64")]
    {
        if std::arch::is_x86_feature_detected!("avx2")
            && std::arch::is_x86_feature_detected!("fma")
        {
            // SAFETY: feature availability checked above; the function body
            // is ordinary safe Rust, only compiled with AVX2/FMA enabled.
            unsafe {
                return conv3x3_hwc_avx2(input, c_in, c_out, weight, bias, out);
            }
        }
    }
    conv3x3_hwc_impl(input, c_in, c_out, weight, bias, out)
}

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2,fma")]
unsafe fn conv3x3_hwc_avx2(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32],
    bias: &[f32],
    out: &mut [f32],
) {
    conv3x3_hwc_impl(input, c_in, c_out, weight, bias, out)
}

#[inline(always)]
fn conv3x3_hwc_impl(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32],
    bias: &[f32],
    out: &mut [f32],
) {
    debug_assert_eq!(input.len(), c_in * HW);
    debug_assert_eq!(weight.len(), 9 * c_in * c_out);
    debug_assert_eq!(out.len(), c_out * HW);

    for y in 0..H {
        for x in 0..W {
            let acc = &mut out[(y * W + x) * c_out..(y * W + x + 1) * c_out];
            acc.copy_from_slice(bias);
            for ky in 0..3usize {
                let sy = y as isize + ky as isize - 1;
                if sy < 0 || sy >= H as isize {
                    continue;
                }
                for kx in 0..3usize {
                    let sx = x as isize + kx as isize - 1;
                    if sx < 0 || sx >= W as isize {
                        continue;
                    }
                    let src =
                        &input[((sy as usize) * W + sx as usize) * c_in..][..c_in];
                    let wk = &weight[((ky * 3 + kx) * c_in) * c_out..][..c_in * c_out];
                    for (ic, &v) in src.iter().enumerate() {
                        if v == 0.0 {
                            continue;
                        }
                        let wrow = &wk[ic * c_out..(ic + 1) * c_out];
                        for (a, &w) in acc.iter_mut().zip(wrow.iter()) {
                            *a += v * w;
                        }
                    }
                }
            }
        }
    }
}

/// 1x1 convolution from an HWC trunk to CHW output planes (the policy and
/// value heads want plane-major output for flat indexing).
pub fn conv1x1_hwc_to_chw(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32], // wire layout [c_out, c_in]
    bias: &[f32],
    out: &mut [f32],
) {
    #[cfg(target_arch = "x86_64")]
    {
        if std::arch::is_x86_feature_detected!("avx2")
            && std::arch::is_x86_feature_detected!("fma")
        {
            // SAFETY: feature availability checked above.
            unsafe {
                return conv1x1_avx2(input, c_in, c_out, weight, bias, out);
            }
        }
    }
    conv1x1_impl(input, c_in, c_out, weight, bias, out)
}

#[cfg(target_arch = "x86_64")]
#[target_feature(enable = "avx2,fma")]
unsafe fn conv1x1_avx2(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32],
    bias: &[f32],
    out: &mut [f32],
) {
    conv1x1_impl(input, c_in, c_out, weight, bias, out)
}

#[inline(always)]
fn conv1x1_impl(
    input: &[f32],
    c_in: usize,
    c_out: usize,
    weight: &[f32],
    bias: &[f32],
    out: &mut [f32],
) {
    debug_assert_eq!(weight.len(), c_out * c_in);
    for oc in 0..c_out {
        let wrow = &weight[oc * c_in..(oc + 1) * c_in];
        let plane = &mut out[oc * HW..(oc + 1) * HW];
        for px in 0..HW {
            let src = &input[px * c_in..(px + 1) * c_in];
            let mut acc = bias[oc];
            for (w, v) in wrow.iter().zip(src.iter()) {
                acc += w * v;
            }
            plane[px] = acc;
        }
    }
}

/// Residual add + ReLU over HWC buffers.
pub fn add_relu(dst: &mut [f32], residual: &[f32]) {
    for (d, r) in dst.iter_mut().zip(residual.iter()) {
        *d += r;
        if *d < 0.0 {
            *d = 0.0;
        }
    }
}

/// Fully connected: input [n_in], weight [n_out, n_in], bias [n_out].
pub fn linear(input: &[f32], n_in: usize, n_out: usize, weight: &[f32], bias: &[f32], out: &mut [f32]) {
    debug_assert_eq!(weight.len(), n_out * n_in);
    for o in 0..n_out {
        let row = &weight[o * n_in..(o + 1) * n_in];
        let mut acc = bias[o];
        for (w, x) in row.iter().zip(input.iter()) {
            acc += w * x;
        }
        out[o] = acc;
    }
}

pub fn relu(x: &mut [f32]) {
    for v in x.iter_mut() {
        if *v < 0.0 {
            *v = 0.0;
        }
    }
}

/// Numerically stable softmax over `logits`, in place.
pub fn softmax(logits: &mut [f32]) {
    let max = logits.iter().cloned().fold(f32::NEG_INFINITY, f32::max);
    let mut sum = 0.0;
    for v in logits.iter_mut() {
        *v = (*v - max).exp();
        sum += *v;
    }
    if sum > 0.0 {
        for v in logits.iter_mut() {
            *v /= sum;
        }
    }
}

/// Masked softmax: entries where mask is false are forced to probability 0.
pub fn masked_softmax(logits: &mut [f32], mask: &[bool]) {
    let mut max = f32::NEG_INFINITY;
    for (v, &m) in logits.iter().zip(mask.iter()) {
        if m && *v > max {
            max = *v;
        }
    }
    if max == f32::NEG_INFINITY {
        logits.fill(0.0);
        return;
    }
    let mut sum = 0.0;
    for (v, &m) in logits.iter_mut().zip(mask.iter()) {
        if m {
            *v = (*v - max).exp();
            sum += *v;
        } else {
            *v = 0.0;
        }
    }
    if sum > 0.0 {
        for v in logits.iter_mut() {
            *v /= sum;
        }
    }
}
