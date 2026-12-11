//! Rough forward-pass timing (run with --release):
//!   cargo test --release -p nn --test bench_forward -- --nocapture

use nn::model::Network;
use std::time::Instant;

fn build_bytes(in_c: u32, c: u32, blocks: u32, vh: u32) -> Vec<u8> {
    let mut bytes = Vec::new();
    bytes.extend_from_slice(b"TNW1");
    for v in [in_c, c, blocks, 8, vh] {
        bytes.extend_from_slice(&v.to_le_bytes());
    }
    let (in_c, c, blocks, vh) = (in_c as usize, c as usize, blocks as usize, vh as usize);
    let mut seed = 0x2545F491u32;
    let mut push = |n: usize, bytes: &mut Vec<u8>| {
        for _ in 0..n {
            seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            let v = ((seed >> 8) as f32 / (1 << 24) as f32 - 0.5) * 0.1;
            bytes.extend_from_slice(&v.to_le_bytes());
        }
    };
    push(c * in_c * 9 + c, &mut bytes);
    for _ in 0..blocks {
        push(c * c * 9 + c + c * c * 9 + c, &mut bytes);
    }
    push(8 * c + 8, &mut bytes);
    push(c + 1, &mut bytes);
    push(2 * c + 2, &mut bytes);
    push(vh * 2 * 784 + vh, &mut bytes);
    push(vh + 1, &mut bytes);
    bytes
}

#[test]
fn bench_forward_sizes() {
    for (c, blocks) in [(48u32, 4u32), (32, 3), (24, 3)] {
        let bytes = build_bytes(24, c, blocks, 64);
        let net = Network::from_bytes(&bytes).unwrap();
        let input = vec![0.1f32; 24 * 784];
        // warmup
        let mut sink = 0.0f32;
        for _ in 0..3 {
            sink += net.forward(&input).value;
        }
        let n = 50;
        let t0 = Instant::now();
        for _ in 0..n {
            sink += net.forward(&input).value;
        }
        let per = t0.elapsed().as_secs_f64() * 1000.0 / n as f64;
        eprintln!("{}ch x {}blocks: {:.2} ms/forward (sink {})", c, blocks, per, sink);
    }
}
