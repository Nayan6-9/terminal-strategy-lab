//! Dependency-free Rust parity runner for `terminal.pure_nn.rust.v1`.
//!
//! The ABI has fixed 40x28x28 + 38 state inputs and a factorised 1x1 spatial
//! trunk.  It deliberately emits logits only; `decoder.py` remains the sole
//! owner of dynamic legality, budgets, path safety, operation order, and game
//! serialization.  The live Python runtime validates checksum-bearing export
//! artifacts before loading; this runner independently validates format,
//! finite numbers, and tensor dimensions for Python/Rust parity gates.

use std::collections::BTreeMap;
use std::env;
use std::fs;
use std::hint::black_box;
use std::time::Instant;

const PLANES: usize = 40;
const SCALARS: usize = 38;
const HIDDEN: usize = 32;
const SIZE: usize = 28;
const CELLS: usize = SIZE * SIZE;

#[derive(Clone, Debug)]
enum Json {
    Null, Bool(bool), Num(f64), Str(String), Arr(Vec<Json>), Obj(BTreeMap<String, Json>),
}

struct Parser { bytes: Vec<u8>, at: usize }
impl Parser {
    fn new(source: &str) -> Self { Self { bytes: source.as_bytes().to_vec(), at: 0 } }
    fn ws(&mut self) { while self.at < self.bytes.len() && self.bytes[self.at].is_ascii_whitespace() { self.at += 1; } }
    fn parse(mut self) -> Result<Json, String> { let value = self.value()?; self.ws(); if self.at != self.bytes.len() { Err("trailing JSON".into()) } else { Ok(value) } }
    fn take(&mut self, value: u8) -> Result<(), String> { self.ws(); if self.bytes.get(self.at) == Some(&value) { self.at += 1; Ok(()) } else { Err(format!("expected JSON byte {}", value)) } }
    fn value(&mut self) -> Result<Json, String> {
        self.ws(); match self.bytes.get(self.at).copied() {
            Some(b'{') => self.object(), Some(b'[') => self.array(), Some(b'"') => Ok(Json::Str(self.string()?)),
            Some(b't') => { self.literal(b"true")?; Ok(Json::Bool(true)) }, Some(b'f') => { self.literal(b"false")?; Ok(Json::Bool(false)) },
            Some(b'n') => { self.literal(b"null")?; Ok(Json::Null) }, Some(b'-') | Some(b'0'..=b'9') => self.number(), _ => Err("expected JSON value".into()),
        }
    }
    fn literal(&mut self, expected: &[u8]) -> Result<(), String> { if self.bytes.get(self.at..self.at + expected.len()) == Some(expected) { self.at += expected.len(); Ok(()) } else { Err("invalid JSON literal".into()) } }
    fn string(&mut self) -> Result<String, String> {
        self.take(b'"')?; let mut out = String::new();
        while let Some(byte) = self.bytes.get(self.at).copied() {
            self.at += 1;
            if byte == b'"' { return Ok(out); }
            if byte != b'\\' { out.push(byte as char); continue; }
            let escaped = self.bytes.get(self.at).copied().ok_or("truncated JSON escape")?; self.at += 1;
            match escaped { b'"' => out.push('"'), b'\\' => out.push('\\'), b'/' => out.push('/'), b'b' => out.push('\u{0008}'), b'f' => out.push('\u{000c}'), b'n' => out.push('\n'), b'r' => out.push('\r'), b't' => out.push('\t'), b'u' => return Err("unicode escapes unsupported by pure-NN ASCII ABI".into()), _ => return Err("invalid JSON escape".into()) }
        }
        Err("unterminated JSON string".into())
    }
    fn number(&mut self) -> Result<Json, String> {
        let start = self.at; while matches!(self.bytes.get(self.at), Some(b'-' | b'+' | b'.' | b'e' | b'E' | b'0'..=b'9')) { self.at += 1; }
        let text = std::str::from_utf8(&self.bytes[start..self.at]).map_err(|_| "invalid number utf8")?;
        let value: f64 = text.parse().map_err(|_| "invalid JSON number")?; if !value.is_finite() { return Err("nonfinite JSON number".into()); } Ok(Json::Num(value))
    }
    fn array(&mut self) -> Result<Json, String> { self.take(b'[')?; let mut values = Vec::new(); self.ws(); if self.bytes.get(self.at) == Some(&b']') { self.at += 1; return Ok(Json::Arr(values)); } loop { values.push(self.value()?); self.ws(); match self.bytes.get(self.at) { Some(b',') => self.at += 1, Some(b']') => { self.at += 1; return Ok(Json::Arr(values)); }, _ => return Err("invalid JSON array".into()), } } }
    fn object(&mut self) -> Result<Json, String> { self.take(b'{')?; let mut values = BTreeMap::new(); self.ws(); if self.bytes.get(self.at) == Some(&b'}') { self.at += 1; return Ok(Json::Obj(values)); } loop { self.ws(); let key = self.string()?; self.take(b':')?; if values.insert(key, self.value()?).is_some() { return Err("duplicate JSON key".into()); } self.ws(); match self.bytes.get(self.at) { Some(b',') => self.at += 1, Some(b'}') => { self.at += 1; return Ok(Json::Obj(values)); }, _ => return Err("invalid JSON object".into()), } } }
}

fn obj(value: &Json) -> Result<&BTreeMap<String, Json>, String> { if let Json::Obj(map) = value { Ok(map) } else { Err("expected JSON object".into()) } }
fn array(value: &Json) -> Result<&Vec<Json>, String> { if let Json::Arr(values) = value { Ok(values) } else { Err("expected JSON array".into()) } }
fn string(value: &Json) -> Result<&str, String> { if let Json::Str(text) = value { Ok(text) } else { Err("expected JSON string".into()) } }
fn field<'a>(value: &'a Json, name: &str) -> Result<&'a Json, String> { obj(value)?.get(name).ok_or_else(|| format!("missing field {name}")) }
fn flatten(value: &Json, output: &mut Vec<f32>) -> Result<(), String> { match value { Json::Num(number) => { if !number.is_finite() || *number < f32::MIN as f64 || *number > f32::MAX as f64 { return Err("nonfinite/out-of-range FP32".into()); } output.push(*number as f32); Ok(()) }, Json::Arr(values) => { for item in values { flatten(item, output)?; } Ok(()) }, _ => Err("expected numeric JSON array".into()), } }

#[derive(Clone)]
struct Tensor { data: Vec<f32> }
struct Model { tensors: BTreeMap<String, Tensor> }
impl Model {
    fn load(root: &Json) -> Result<Self, String> {
        if string(field(root, "format")?)? != "terminal.pure_nn.rust.v1" { return Err("Rust artifact format differs".into()); }
        let objects = obj(field(root, "tensors")?)?; let mut tensors = BTreeMap::new();
        for (name, raw) in objects { let mut data = Vec::new(); flatten(field(raw, "data")?, &mut data)?; tensors.insert(name.clone(), Tensor { data }); }
        let model = Self { tensors };
        for (name, count) in required_shapes() { if model.tensor(name)?.data.len() != count { return Err(format!("tensor {name} has wrong length")); } }
        Ok(model)
    }
    fn tensor(&self, name: &str) -> Result<&Tensor, String> { self.tensors.get(name).ok_or_else(|| format!("missing tensor {name}")) }
    fn linear(&self, name: &str, rows: usize, cols: usize, input: &[f32]) -> Result<Vec<f32>, String> {
        if input.len() != cols { return Err(format!("{name} input width mismatch")); }
        let weight = &self.tensor(&format!("{name}.weight"))?.data; let bias = &self.tensor(&format!("{name}.bias"))?.data;
        if weight.len() != rows * cols || bias.len() != rows { return Err(format!("{name} tensor shape mismatch")); }
        let mut output = vec![0.0; rows]; for row in 0..rows { let mut sum = bias[row]; for column in 0..cols { sum += weight[row * cols + column] * input[column]; } output[row] = sum; } Ok(output)
    }
}
fn required_shapes() -> Vec<(&'static str, usize)> {
    let mut values = vec![
        ("global.weight", HIDDEN*(PLANES+SCALARS)), ("global.bias", HIDDEN), ("global2.weight", HIDDEN*HIDDEN), ("global2.bias", HIDDEN),
        ("local.weight", HIDDEN*PLANES), ("local.bias", HIDDEN), ("intent.weight", 7*HIDDEN), ("intent.bias", 7),
        ("stationary_steps.weight", 4*HIDDEN), ("stationary_steps.bias", 4), ("stationary_op.weight", 5*HIDDEN), ("stationary_op.bias", 5),
        ("stationary_cell.weight", 5*HIDDEN), ("stationary_cell.bias", 5), ("mobile_packets.weight", 3*HIDDEN), ("mobile_packets.bias", 3),
        ("mobile_unit.weight", 6*HIDDEN), ("mobile_unit.bias", 6), ("mobile_cell.weight", 2*HIDDEN), ("mobile_cell.bias", 2),
        ("mobile_count.weight", 10*HIDDEN), ("mobile_count.bias", 10), ("sp_budget.weight", 5*HIDDEN), ("sp_budget.bias", 5), ("mp_budget.weight", 5*HIDDEN), ("mp_budget.bias", 5),
        ("wdl.weight", 3*HIDDEN), ("wdl.bias", 3), ("breach.weight", 3*HIDDEN), ("breach.bias", 3), ("route.weight", 3*HIDDEN), ("route.bias", 3), ("damage.weight", 2*HIDDEN), ("damage.bias", 2),
    ]; values.sort_by_key(|item| item.0); values
}
fn relu(values: &mut [f32]) { for value in values { if *value < 0.0 { *value = 0.0; } } }
fn dot_row(data: &[f32], row: usize, values: &[f32]) -> f32 { let mut sum = 0.0; for index in 0..values.len() { sum += data[row * values.len() + index] * values[index]; } sum }

struct Output { heads: BTreeMap<String, Vec<f32>>, stationary: Vec<Vec<f32>>, mobile_cell: Vec<Vec<f32>> }
fn forward(model: &Model, feature: &Json) -> Result<Output, String> {
    let tensor = field(feature, "tensor")?; let mut raw = Vec::new(); flatten(tensor, &mut raw)?; if raw.len() != PLANES * CELLS { return Err("feature tensor shape differs from 40x28x28".into()); }
    let mut scalars = Vec::new(); flatten(field(feature, "scalars")?, &mut scalars)?; if scalars.len() != SCALARS { return Err("feature scalar count differs".into()); }
    let mut means = vec![0.0; PLANES]; for plane in 0..PLANES { for cell in 0..CELLS { means[plane] += raw[plane*CELLS+cell]; } means[plane] /= CELLS as f32; }
    means.extend(scalars); let mut hidden = model.linear("global", HIDDEN, PLANES+SCALARS, &means)?; relu(&mut hidden); hidden = model.linear("global2", HIDDEN, HIDDEN, &hidden)?; relu(&mut hidden);
    let sw = &model.tensor("stationary_cell.weight")?.data; let sb = &model.tensor("stationary_cell.bias")?.data; let mw = &model.tensor("mobile_cell.weight")?.data; let mb = &model.tensor("mobile_cell.bias")?.data;
    let mut stationary = vec![vec![0.0; CELLS]; 5]; let mut mobile_cell = vec![vec![0.0; CELLS]; 2];
    for cell in 0..CELLS { let local_input: Vec<f32> = (0..PLANES).map(|plane| raw[plane*CELLS+cell]).collect(); let mut local = model.linear("local", HIDDEN, PLANES, &local_input)?; relu(&mut local); for index in 0..HIDDEN { local[index] += hidden[index]; }
        for operation in 0..5 { stationary[operation][cell] = sb[operation] + dot_row(sw, operation, &local); } for packet in 0..2 { mobile_cell[packet][cell] = mb[packet] + dot_row(mw, packet, &local); }
    }
    let mut heads = BTreeMap::new(); for (name, rows) in [("intent",7usize),("stationary_steps",4),("stationary_op",5),("mobile_packets",3),("mobile_unit",6),("mobile_count",10),("sp_budget",5),("mp_budget",5),("wdl",3),("breach",3),("route",3),("damage",2)] { heads.insert(name.into(), model.linear(name, rows, HIDDEN, &hidden)?); }
    Ok(Output { heads, stationary, mobile_cell })
}

fn compare(expected: &Json, actual: &[f32], atol: f32, label: &str) -> Result<(), String> { let mut values = Vec::new(); flatten(expected, &mut values)?; if values.len() != actual.len() { return Err(format!("{label} length differs")); } for (index, (left, right)) in values.iter().zip(actual).enumerate() { if (*left - *right).abs() > atol { return Err(format!("{label}[{index}] differs: {left} vs {right}")); } } Ok(()) }
fn parity(model: &Model, fixture: &Json, atol: f32) -> Result<(), String> {
    if string(field(fixture, "format")?)? != "terminal.pure_nn.parity_fixture.v1" { return Err("parity fixture format differs".into()); }
    let output = forward(model, field(fixture, "feature")?)?; let expected = field(fixture, "expected")?;
    for name in ["intent","stationary_steps","stationary_op","mobile_packets","sp_budget","mp_budget","wdl","breach","route","damage"] { compare(field(expected,name)?, output.heads.get(name).ok_or("missing output head")?, atol, name)?; }
    let mobile_units = output.heads.get("mobile_unit").ok_or("missing mobile unit")?; compare(field(expected,"mobile_unit")?, mobile_units, atol, "mobile_unit")?;
    let mobile_counts = output.heads.get("mobile_count").ok_or("missing mobile count")?; compare(field(expected,"mobile_count")?, mobile_counts, atol, "mobile_count")?;
    let mut stationary = Vec::new(); for row in &output.stationary { stationary.extend_from_slice(row); } compare(field(expected,"stationary_cell")?, &stationary, atol, "stationary_cell")?;
    let mut mobile_cell = Vec::new(); for row in &output.mobile_cell { mobile_cell.extend_from_slice(row); } compare(field(expected,"mobile_cell")?, &mobile_cell, atol, "mobile_cell")?; Ok(())
}
fn percentile(sorted: &[u128], percent: usize) -> u128 {
    let last = sorted.len().saturating_sub(1);
    let index = (last * percent + 99) / 100;
    sorted[index.min(last)]
}
fn benchmark(model: &Model, fixture: &Json, warmup: usize, iterations: usize) -> Result<(), String> {
    if string(field(fixture, "format")?)? != "terminal.pure_nn.parity_fixture.v1" { return Err("benchmark fixture format differs".into()); }
    let feature = field(fixture, "feature")?;
    for _ in 0..warmup { black_box(forward(model, feature)?); }
    let mut timings = Vec::with_capacity(iterations);
    for _ in 0..iterations {
        let started = Instant::now();
        black_box(forward(model, feature)?);
        timings.push(started.elapsed().as_nanos());
    }
    timings.sort_unstable();
    let mean_ns = timings.iter().copied().sum::<u128>() as f64 / iterations as f64;
    println!(
        "{{\"format\":\"terminal.pure_nn.rust.benchmark.v1\",\"forward_only\":true,\"warmup\":{},\"iterations\":{},\"mean_us\":{:.3},\"p50_us\":{:.3},\"p95_us\":{:.3},\"p99_us\":{:.3},\"max_us\":{:.3}}}",
        warmup, iterations, mean_ns / 1000.0, percentile(&timings, 50) as f64 / 1000.0,
        percentile(&timings, 95) as f64 / 1000.0, percentile(&timings, 99) as f64 / 1000.0,
        timings[timings.len() - 1] as f64 / 1000.0,
    );
    Ok(())
}
fn main() {
    if let Err(error) = run() { eprintln!("terminal-pure-nn-rust: {error}"); std::process::exit(2); }
}
fn run() -> Result<(), String> {
    let usage = "usage: terminal-pure-nn-rust <parity|benchmark> --model MODEL.json --fixture FIXTURE.json [--atol 1e-5] [--warmup 10] [--iterations 100]";
    let mut args = env::args().skip(1); let command = args.next().ok_or(usage)?;
    if command != "parity" && command != "benchmark" { return Err(usage.into()); }
    let mut options = BTreeMap::new(); while let Some(key) = args.next() { let value = args.next().ok_or("missing option value")?; options.insert(key, value); }
    let model_path = options.get("--model").ok_or("missing --model")?; let fixture_path = options.get("--fixture").ok_or("missing --fixture")?;
    let model_json = Parser::new(&fs::read_to_string(model_path).map_err(|error| error.to_string())?).parse()?; let fixture_json = Parser::new(&fs::read_to_string(fixture_path).map_err(|error| error.to_string())?).parse()?;
    let model = Model::load(&model_json)?;
    if command == "parity" {
        let atol = options.get("--atol").map(|value| value.parse::<f32>().map_err(|_| "invalid --atol".to_string())).transpose()?.unwrap_or(1e-5); if !atol.is_finite() || atol < 0.0 { return Err("--atol must be finite and nonnegative".into()); }
        parity(&model, &fixture_json, atol)?; println!("{{\"format\":\"terminal.pure_nn.rust.parity.v1\",\"ok\":true,\"atol\":{atol}}}"); Ok(())
    } else {
        let warmup = options.get("--warmup").map(|value| value.parse::<usize>().map_err(|_| "invalid --warmup".to_string())).transpose()?.unwrap_or(10);
        let iterations = options.get("--iterations").map(|value| value.parse::<usize>().map_err(|_| "invalid --iterations".to_string())).transpose()?.unwrap_or(100);
        if warmup > 100_000 || iterations == 0 || iterations > 100_000 { return Err("benchmark counts are outside 1..=100000".into()); }
        benchmark(&model, &fixture_json, warmup, iterations)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test] fn parses_numbers_and_objects() { let value = Parser::new("{\"x\":[1,-2.5e1]}").parse().unwrap(); assert_eq!(array(field(&value,"x").unwrap()).unwrap().len(), 2); }
    #[test] fn percentile_uses_nearest_rank_ceiling() { assert_eq!(percentile(&[1, 2, 3, 4, 5], 95), 5); }
}
