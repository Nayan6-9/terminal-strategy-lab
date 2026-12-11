//! Policy/value network: a small residual CNN whose architecture must match
//! training/model.py exactly. Weights are loaded from the flat binary format
//! written by training/export_weights.py (batchnorm already folded).
//!
//! Weights file layout (little-endian):
//!   magic:   4 bytes  -- "TNW1" (trained) or "TNW0" (untrained placeholder)
//!   header:  5 x u32  -- in_channels, channels, blocks, policy_planes,
//!                        value_hidden
//!   tensors: f32[]    -- in fixed order:
//!     stem conv3x3 [c, in, 3, 3], bias [c]
//!     per block: conv3x3 [c, c, 3, 3], bias [c] (x2)
//!     policy conv1x1 [p, c], bias [p]
//!     end-turn linear [1, c], bias [1]      (applied to global-avg-pooled trunk)
//!     value conv1x1 [2, c], bias [2]
//!     value fc1 [vh, 2*784], bias [vh]
//!     value fc2 [1, vh], bias [1]

use crate::ops::*;

pub const POLICY_SIZE: usize = 8 * HW + 1; // 8 action planes + END_TURN
pub const END_TURN_INDEX: usize = 8 * HW;

pub struct Network {
    pub in_channels: usize,
    pub channels: usize,
    pub blocks: usize,
    pub policy_planes: usize,
    pub value_hidden: usize,
    stem_w: Vec<f32>,
    stem_b: Vec<f32>,
    block_w: Vec<(Vec<f32>, Vec<f32>, Vec<f32>, Vec<f32>)>, // (w1, b1, w2, b2)
    policy_w: Vec<f32>,
    policy_b: Vec<f32>,
    end_turn_w: Vec<f32>,
    end_turn_b: f32,
    value_conv_w: Vec<f32>,
    value_conv_b: Vec<f32>,
    value_fc1_w: Vec<f32>,
    value_fc1_b: Vec<f32>,
    value_fc2_w: Vec<f32>,
    value_fc2_b: f32,
    /// Optional candidate-value head (present in TNW2 weights). Same shape as
    /// the value head; estimates the one-step value of the deployment held in
    /// the input's pending planes.
    q: Option<QHead>,
}

struct QHead {
    conv_w: Vec<f32>,
    conv_b: Vec<f32>,
    fc1_w: Vec<f32>,
    fc1_b: Vec<f32>,
    fc2_w: Vec<f32>,
    fc2_b: f32,
}

pub struct Output {
    /// Raw policy logits, length POLICY_SIZE. Index = plane * 784 + y*28 + x;
    /// planes 0..5 place wall/support/turret/scout/demolisher/interceptor,
    /// plane 6 upgrades, plane 7 removes; last index is END_TURN.
    pub policy_logits: Vec<f32>,
    /// Position value in [-1, 1] from the perspective of the player to move.
    pub value: f32,
    /// Candidate value in [-1, 1] (None when the weights have no Q-head).
    pub q: Option<f32>,
}

struct Reader<'a> {
    bytes: &'a [u8],
    pos: usize,
}

impl<'a> Reader<'a> {
    fn u32(&mut self) -> Option<u32> {
        let b = self.bytes.get(self.pos..self.pos + 4)?;
        self.pos += 4;
        Some(u32::from_le_bytes([b[0], b[1], b[2], b[3]]))
    }

    fn f32s(&mut self, n: usize) -> Option<Vec<f32>> {
        let b = self.bytes.get(self.pos..self.pos + 4 * n)?;
        self.pos += 4 * n;
        let mut v = Vec::with_capacity(n);
        for c in b.chunks_exact(4) {
            v.push(f32::from_le_bytes([c[0], c[1], c[2], c[3]]));
        }
        Some(v)
    }
}

impl Network {
    /// Returns None for the untrained placeholder or a malformed file, in
    /// which case the bot falls back to its heuristic strategy.
    pub fn from_bytes(bytes: &[u8]) -> Option<Network> {
        if bytes.len() < 4 {
            return None;
        }
        let has_q = match &bytes[0..4] {
            b"TNW1" => false,
            b"TNW2" => true,
            _ => return None,
        };
        let mut r = Reader { bytes, pos: 4 };
        let in_channels = r.u32()? as usize;
        let channels = r.u32()? as usize;
        let blocks = r.u32()? as usize;
        let policy_planes = r.u32()? as usize;
        let value_hidden = r.u32()? as usize;
        if policy_planes != 8 || in_channels == 0 || channels == 0 {
            return None;
        }

        // Conv weights arrive in wire OIHW; transpose once to [kh,kw,ci,co]
        // for the channels-last inference kernels.
        let stem_w = conv_weights_to_kkio(&r.f32s(channels * in_channels * 9)?, channels, in_channels, 3);
        let stem_b = r.f32s(channels)?;
        let mut block_w = Vec::with_capacity(blocks);
        for _ in 0..blocks {
            let w1 = conv_weights_to_kkio(&r.f32s(channels * channels * 9)?, channels, channels, 3);
            let b1 = r.f32s(channels)?;
            let w2 = conv_weights_to_kkio(&r.f32s(channels * channels * 9)?, channels, channels, 3);
            let b2 = r.f32s(channels)?;
            block_w.push((w1, b1, w2, b2));
        }
        let policy_w = r.f32s(policy_planes * channels)?;
        let policy_b = r.f32s(policy_planes)?;
        let end_turn_w = r.f32s(channels)?;
        let end_turn_b = r.f32s(1)?[0];
        let value_conv_w = r.f32s(2 * channels)?;
        let value_conv_b = r.f32s(2)?;
        let value_fc1_w = r.f32s(value_hidden * 2 * HW)?;
        let value_fc1_b = r.f32s(value_hidden)?;
        let value_fc2_w = r.f32s(value_hidden)?;
        let value_fc2_b = r.f32s(1)?[0];

        let q = if has_q {
            Some(QHead {
                conv_w: r.f32s(2 * channels)?,
                conv_b: r.f32s(2)?,
                fc1_w: r.f32s(value_hidden * 2 * HW)?,
                fc1_b: r.f32s(value_hidden)?,
                fc2_w: r.f32s(value_hidden)?,
                fc2_b: r.f32s(1)?[0],
            })
        } else {
            None
        };

        Some(Network {
            in_channels,
            channels,
            blocks,
            policy_planes,
            value_hidden,
            stem_w,
            stem_b,
            block_w,
            policy_w,
            policy_b,
            end_turn_w,
            end_turn_b,
            value_conv_w,
            value_conv_b,
            value_fc1_w,
            value_fc1_b,
            value_fc2_w,
            value_fc2_b,
            q,
        })
    }

    /// Whether these weights carry a candidate-value (Q) head.
    pub fn has_q(&self) -> bool {
        self.q.is_some()
    }

    /// Loads the weights embedded in the binary at compile time.
    pub fn embedded() -> Option<Network> {
        static BYTES: &[u8] = include_bytes!("../weights.bin");
        Network::from_bytes(BYTES)
    }

    /// input: [in_channels, 28, 28] flattened (CHW; transposed internally).
    pub fn forward(&self, input: &[f32]) -> Output {
        let c = self.channels;
        // Transpose input to channels-last once; all trunk convs run HWC.
        let mut input_hwc = vec![0.0f32; self.in_channels * HW];
        to_hwc(input, self.in_channels, &mut input_hwc);

        let mut trunk = vec![0.0f32; c * HW];
        conv3x3_hwc(&input_hwc, self.in_channels, c, &self.stem_w, &self.stem_b, &mut trunk);
        relu(&mut trunk);

        let mut tmp1 = vec![0.0f32; c * HW];
        let mut tmp2 = vec![0.0f32; c * HW];
        for (w1, b1, w2, b2) in &self.block_w {
            conv3x3_hwc(&trunk, c, c, w1, b1, &mut tmp1);
            relu(&mut tmp1);
            conv3x3_hwc(&tmp1, c, c, w2, b2, &mut tmp2);
            add_relu(&mut tmp2, &trunk);
            std::mem::swap(&mut trunk, &mut tmp2);
        }

        // Policy head (CHW planes for flat action indexing).
        let mut policy_logits = vec![0.0f32; POLICY_SIZE];
        conv1x1_hwc_to_chw(
            &trunk,
            c,
            self.policy_planes,
            &self.policy_w,
            &self.policy_b,
            &mut policy_logits[0..self.policy_planes * HW],
        );
        // END_TURN logit from global average pooling.
        let mut pooled = vec![0.0f32; c];
        for px in 0..HW {
            let src = &trunk[px * c..(px + 1) * c];
            for (p, &v) in pooled.iter_mut().zip(src.iter()) {
                *p += v;
            }
        }
        for p in pooled.iter_mut() {
            *p /= HW as f32;
        }
        let mut et = self.end_turn_b;
        for (w, x) in self.end_turn_w.iter().zip(pooled.iter()) {
            et += w * x;
        }
        policy_logits[END_TURN_INDEX] = et;

        // Value head.
        let mut vplanes = vec![0.0f32; 2 * HW];
        conv1x1_hwc_to_chw(&trunk, c, 2, &self.value_conv_w, &self.value_conv_b, &mut vplanes);
        relu(&mut vplanes);
        let mut hidden = vec![0.0f32; self.value_hidden];
        linear(&vplanes, 2 * HW, self.value_hidden, &self.value_fc1_w, &self.value_fc1_b, &mut hidden);
        relu(&mut hidden);
        let mut out = [0.0f32];
        linear(&hidden, self.value_hidden, 1, &self.value_fc2_w, &[self.value_fc2_b], &mut out);

        // Candidate-value head (identical structure to the value head).
        let q = self.q.as_ref().map(|q| {
            let mut qplanes = vec![0.0f32; 2 * HW];
            conv1x1_hwc_to_chw(&trunk, c, 2, &q.conv_w, &q.conv_b, &mut qplanes);
            relu(&mut qplanes);
            let mut qh = vec![0.0f32; self.value_hidden];
            linear(&qplanes, 2 * HW, self.value_hidden, &q.fc1_w, &q.fc1_b, &mut qh);
            relu(&mut qh);
            let mut qo = [0.0f32];
            linear(&qh, self.value_hidden, 1, &q.fc2_w, &[q.fc2_b], &mut qo);
            qo[0].tanh()
        });

        Output {
            policy_logits,
            value: out[0].tanh(),
            q,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Builds a tiny random-ish network in the wire format and checks the
    /// loader and forward pass shape out correctly.
    fn build_bytes(in_c: u32, c: u32, blocks: u32, vh: u32, with_q: bool) -> Vec<u8> {
        let mut bytes = Vec::new();
        bytes.extend_from_slice(if with_q { b"TNW2" } else { b"TNW1" });
        for v in [in_c, c, blocks, 8, vh] {
            bytes.extend_from_slice(&v.to_le_bytes());
        }
        let (in_c, c, blocks, vh) = (in_c as usize, c as usize, blocks as usize, vh as usize);
        let mut push_f32s = |n: usize, scale: f32| {
            let mut seed = 0x12345678u32;
            for _ in 0..n {
                seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                let v = ((seed >> 8) as f32 / (1 << 24) as f32 - 0.5) * scale;
                bytes.extend_from_slice(&v.to_le_bytes());
            }
        };
        push_f32s(c * in_c * 9 + c, 0.1);
        for _ in 0..blocks {
            push_f32s(c * c * 9 + c + c * c * 9 + c, 0.05);
        }
        push_f32s(8 * c + 8, 0.1);
        push_f32s(c + 1, 0.1);
        push_f32s(2 * c + 2, 0.1);
        push_f32s(vh * 2 * HW + vh, 0.01);
        push_f32s(vh + 1, 0.1);
        if with_q {
            // Q-head: same tensor sizes as the value head.
            push_f32s(2 * c + 2, 0.1);
            push_f32s(vh * 2 * HW + vh, 0.01);
            push_f32s(vh + 1, 0.1);
        }
        bytes
    }

    #[test]
    fn load_and_forward() {
        let bytes = build_bytes(22, 16, 2, 32, false);
        let net = Network::from_bytes(&bytes).expect("load");
        assert!(!net.has_q());
        let input = vec![0.5f32; 22 * HW];
        let out = net.forward(&input);
        assert_eq!(out.policy_logits.len(), POLICY_SIZE);
        assert!(out.value.is_finite());
        assert!((-1.0..=1.0).contains(&out.value));
        assert!(out.q.is_none());
    }

    #[test]
    fn load_and_forward_with_q() {
        let bytes = build_bytes(22, 16, 2, 32, true);
        let net = Network::from_bytes(&bytes).expect("load");
        assert!(net.has_q());
        let input = vec![0.5f32; 22 * HW];
        let out = net.forward(&input);
        let q = out.q.expect("q present");
        assert!(q.is_finite() && (-1.0..=1.0).contains(&q));
        // Exactly all bytes consumed: no trailing/short read.
        assert!(Network::from_bytes(&bytes[..bytes.len() - 1]).is_none());
    }

    #[test]
    fn placeholder_returns_none() {
        assert!(Network::from_bytes(b"TNW0").is_none());
        assert!(Network::from_bytes(b"").is_none());
    }
}
