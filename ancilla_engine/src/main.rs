//! Deus Ancilla Micro-Engine (MIT / Apache-2.0, Clean-Room Implementation)
//!
//! Zero-dependency native CPU neural intent & PC-command router:
//! - Single-file `.deus` binary container mapped zero-copy via Win32 `CreateFileMappingW` / `MapViewOfFile`
//! - Fast Walsh-Hadamard (H_64) rotated spherical 4-bit Lloyd-Max quantization (WH4, 4.5 bpw)
//! - Rolling word 1/2/3-gram + char-3-gram FNV-1a Engram lexical memory + Gated Attention + SwiGLU block
//! - Dedicated calibrated Confidence probe + deterministic FSM slot & OS-critical-process safety guard
//! - Zero network sockets, zero telemetry, 0 MiB GPU VRAM.

use std::env;
use std::fs::File;
use std::io::{self, BufRead, Read, Write};
use std::path::Path;
use std::slice;
use std::time::Instant;

const MAGIC: u32 = 0x5355_4544; // "DEUS" little-endian
// v2: 29-intent schema (added set_stance, restore_baseline, toggle_autopilot,
// why_stutter, scan_anomalies, xray_process). Bumped so a v1 .deus is refused
// loudly instead of being mis-sliced against the new bias/confidence layout.
const FORMAT_VERSION: u32 = 2;
const ALIGN: usize = 64;
const GROUP: usize = 64;

const D_MODEL: usize = 128;
const D_FF: usize = 256;
const ENGRAM_SLOTS: usize = 4096;
const NUM_HEADS: usize = 4;
const HEAD_DIM: usize = D_MODEL / NUM_HEADS;

// Optimal 16-level Lloyd-Max centroids for N(0, 1), pre-scaled by 1/sqrt(64) = 0.125 during quant/dequant
const LLOYD_MAX_4BIT: [f32; 16] = [
    -2.7326, -2.0690, -1.6180, -1.2562, -0.9424, -0.6568, -0.3881, -0.1284,
     0.1284,  0.3881,  0.6568,  0.9424,  1.2562,  1.6180,  2.0690,  2.7326,
];

pub const INTENTS: [&str; 29] = [
    "kill_frozen",        // 0: terminate hung / not-responding windows
    "scan_frozen",        // 1: check for frozen / stuck apps without killing
    "kill_process",       // 2: terminate specific named app or PID
    "trim_memory",        // 3: empty working sets / clean background RAM
    "set_priority",       // 4: boost or throttle process CPU priority
    "restart_explorer",   // 5: restart Windows Explorer shell / taskbar
    "diagnose_pc",        // 6: bottleneck, thermal, VRAM & hog forensics
    "nav_performance",    // 7: open Performance dashboard
    "nav_processes",      // 8: open Processes (optional sort/filter)
    "nav_specs",          // 9: open CPU-Z / GPU-Z / Memory specs
    "nav_sensors",        // 10: open Thermals & Sensors
    "nav_tuner",          // 11: open Tuner & Fans
    "nav_lighting",       // 12: open Lighting Studio
    "nav_agents",         // 13: open Work & Agents / Fabric View
    "nav_evidence",       // 14: open Evidence
    "nav_settings",       // 15: open Settings
    "set_theme",          // 16: switch UI theme (forerunner, cybermetal, cryocore, hellforge, synthwave, thermalsync)
    "set_lighting",       // 17: change RGB lighting effect / color / zone
    "set_cpu_graph",      // 18: switch between all 32 logical cores and overall CPU graph
    "toggle_ui",          // 19: collapse/expand sidebar, toggle 3D rig, toggle 0-FX bench mode
    "set_fan_preset",     // 20: apply ASUS Fan Xpert preset (Regular, Turbo, Full Blast)
    "set_alert",          // 21: add sensor threshold alert or export CSV
    "set_stance",         // 22: apply performance base state (apex / balanced / cryo)
    "restore_baseline",   // 23: revert tuning / base-state changes back to stock
    "toggle_autopilot",   // 24: enable / disable the auto-tuner loop
    "why_stutter",        // 25: post-hoc stutter / lag-spike forensics (flight recorder)
    "scan_anomalies",     // 26: memory-leak / livelock / runaway-thread anomaly scan
    "xray_process",       // 27: deep-inspect a process by name or PID (read-only)
    "unknown",            // 28: out-of-domain / ambient speech rejection class
];

const PROTECTED_PROCS: [&str; 22] = [
    "system", "registry", "Idle", "smss", "csrss", "wininit", "services", "lsass",
    "lsm", "winlogon", "svchost", "dwm", "fontdrvhost", "sihost", "taskhostw",
    "spoolsv", "audiodg", "WUDFHost", "MsMpEng", "Memory Compression",
    "deustaskmanager", "deussensorhelper",
];

// ---- Win32 Read-Only Memory Mapping (Zero-Copy `.deus` Loader) ----
#[cfg(windows)]
mod win_mmap {
    use std::fs::File;
    use std::io;
    use std::os::windows::io::AsRawHandle;
    use std::ptr;

    type Handle = *mut core::ffi::c_void;
    const PAGE_READONLY: u32 = 0x02;
    const FILE_MAP_READ: u32 = 0x0004;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateFileMappingW(
            hFile: Handle,
            lpFileMappingAttributes: *mut core::ffi::c_void,
            flProtect: u32,
            dwMaximumSizeHigh: u32,
            dwMaximumSizeLow: u32,
            lpName: *const u16,
        ) -> Handle;
        fn MapViewOfFile(
            hFileMappingObject: Handle,
            dwDesiredAccess: u32,
            dwFileOffsetHigh: u32,
            dwFileOffsetLow: u32,
            dwNumberOfBytesToMap: usize,
        ) -> *const u8;
        fn UnmapViewOfFile(lpBaseAddress: *const u8) -> i32;
        fn CloseHandle(hObject: Handle) -> i32;
    }

    pub struct MappedFile {
        ptr: *const u8,
        len: usize,
        map_handle: Handle,
        _file: File,
    }

    impl MappedFile {
        pub fn open(file: File) -> io::Result<Self> {
            let len = file.metadata()?.len() as usize;
            if len < 128 {
                return Err(io::Error::new(io::ErrorKind::InvalidData, "file too small"));
            }
            unsafe {
                let map_handle = CreateFileMappingW(
                    file.as_raw_handle() as Handle,
                    ptr::null_mut(),
                    PAGE_READONLY,
                    0,
                    0,
                    ptr::null(),
                );
                if map_handle.is_null() {
                    return Err(io::Error::last_os_error());
                }
                let ptr = MapViewOfFile(map_handle, FILE_MAP_READ, 0, 0, len);
                if ptr.is_null() {
                    CloseHandle(map_handle);
                    return Err(io::Error::last_os_error());
                }
                Ok(Self { ptr, len, map_handle, _file: file })
            }
        }
        pub fn as_slice(&self) -> &[u8] {
            unsafe { core::slice::from_raw_parts(self.ptr, self.len) }
        }
    }

    impl Drop for MappedFile {
        fn drop(&mut self) {
            unsafe {
                if !self.ptr.is_null() {
                    UnmapViewOfFile(self.ptr);
                }
                if !self.map_handle.is_null() {
                    CloseHandle(self.map_handle);
                }
            }
        }
    }
}

// ---- Fast Orthogonal 64-Point Walsh-Hadamard Butterfly (O(N log N), Zero Multiplies) ----
#[inline]
fn fwht64_inplace(x: &mut [f32; GROUP]) {
    let mut h = 1usize;
    while h < GROUP {
        let step = h << 1;
        let mut i = 0usize;
        while i < GROUP {
            for j in i..(i + h) {
                let u = x[j];
                let v = x[j + h];
                x[j] = u + v;
                x[j + h] = u - v;
            }
            i += step;
        }
        h = step;
    }
    // Normalized orthogonal scaling: 1 / sqrt(64) = 0.125
    for v in x.iter_mut() {
        *v *= 0.125;
    }
}

// Quantize an [rows, cols] matrix (cols multiple of 64) into WH4:
// Returns (packed_nibbles, group_norms_f32)
fn quantize_wh4(weights: &[f32], rows: usize, cols: usize) -> (Vec<u8>, Vec<f32>) {
    assert_eq!(cols % GROUP, 0);
    assert_eq!(weights.len(), rows * cols);
    let groups_per_row = cols / GROUP;
    let mut packed = vec![0u8; rows * cols / 2];
    let mut norms = vec![0.0f32; rows * groups_per_row];
    let cb: [f32; 16] = LLOYD_MAX_4BIT.map(|c| c * 0.125);

    for r in 0..rows {
        for g in 0..groups_per_row {
            let base = r * cols + g * GROUP;
            let mut block = [0.0f32; GROUP];
            block.copy_from_slice(&weights[base..base + GROUP]);
            fwht64_inplace(&mut block);
            let mut sum_sq = 0.0f32;
            for &v in &block {
                sum_sq += v * v;
            }
            if sum_sq < 1e-12 {
                norms[r * groups_per_row + g] = 0.0;
                continue;
            }
            let norm = sum_sq.sqrt();
            norms[r * groups_per_row + g] = norm;
            let inv_norm = 1.0 / norm;
            let p_base = base / 2;
            for k in 0..(GROUP / 2) {
                let u0 = block[2 * k] * inv_norm;
                let u1 = block[2 * k + 1] * inv_norm;
                let idx0 = nearest_cb(&cb, u0);
                let idx1 = nearest_cb(&cb, u1);
                packed[p_base + k] = (idx0 & 0x0F) | ((idx1 & 0x0F) << 4);
            }
        }
    }
    (packed, norms)
}

#[inline]
fn nearest_cb(cb: &[f32; 16], val: f32) -> u8 {
    let mut best = 0u8;
    let mut best_d = (val - cb[0]).abs();
    for i in 1..16 {
        let d = (val - cb[i]).abs();
        if d < best_d {
            best_d = d;
            best = i as u8;
        }
    }
    best
}

// Fast WH4 Matrix-Vector Multiply WITHOUT decompressing weights to RAM!
// Uses the orthogonal identity: <w, x> = <H(c * norm), x> = norm * <c, H(x)>!
// Notice that rotating the INPUT vector x once by H_64 lets us dot-product directly
// against the 4-bit codebook indices in O(rows * cols) with ZERO per-row Hadamard transforms!
fn wh4_matvec(
    packed: &[u8],
    norms: &[f32],
    codebook_unit: &[f32; 16],
    rows: usize,
    cols: usize,
    x: &[f32],
    out: &mut [f32],
) {
    let groups = cols / GROUP;
    let mut x_rot = vec![0.0f32; cols];
    for g in 0..groups {
        let mut blk = [0.0f32; GROUP];
        blk.copy_from_slice(&x[g * GROUP..(g + 1) * GROUP]);
        fwht64_inplace(&mut blk);
        x_rot[g * GROUP..(g + 1) * GROUP].copy_from_slice(&blk);
    }

    for r in 0..rows {
        let mut row_acc = 0.0f32;
        let row_byte_base = (r * cols) / 2;
        let norm_base = r * groups;
        for g in 0..groups {
            let p = &packed[row_byte_base + g * (GROUP / 2)..row_byte_base + (g + 1) * (GROUP / 2)];
            let xr = &x_rot[g * GROUP..(g + 1) * GROUP];
            let mut grp_dot = 0.0f32;
            for k in 0..(GROUP / 2) {
                let byte = p[k];
                let c0 = codebook_unit[(byte & 0x0F) as usize];
                let c1 = codebook_unit[(byte >> 4) as usize];
                grp_dot += c0 * xr[2 * k] + c1 * xr[2 * k + 1];
            }
            row_acc += grp_dot * norms[norm_base + g];
        }
        out[r] = row_acc;
    }
}

#[inline]
fn rms_norm(x: &[f32], scale: &[f32], out: &mut [f32]) {
    let mut sq = 0.0f32;
    for &v in x {
        sq += v * v;
    }
    let inv = 1.0 / (sq / (x.len() as f32) + 1e-6).sqrt();
    for i in 0..x.len() {
        out[i] = x[i] * inv * (1.0 + scale[i]);
    }
}

#[inline]
fn silu(v: f32) -> f32 {
    v / (1.0 + (-v).exp())
}

// ---- Rolling N-Gram & Char-3-Gram FNV-1a Engram Hasher ----
#[inline]
fn fnv1a_u32(bytes: &[u8], seed: u32) -> u32 {
    let mut h = 0x811C_9DC5u32 ^ seed;
    for &b in bytes {
        h ^= b as u32;
        h = h.wrapping_mul(0x0100_0193);
    }
    h ^ (h >> 15)
}

fn tokenize_words(text: &str) -> Vec<String> {
    let mut out = Vec::new();
    let mut cur = String::new();
    for ch in text.chars() {
        if ch == '\'' || ch == '’' {
            // Collapse contractions ("don't" -> "dont", "what's" -> "whats")
            continue;
        } else if ch.is_ascii_alphanumeric() || ch == '_' || ch == '-' || ch == '.' {
            cur.push(ch.to_ascii_lowercase());
        } else if !cur.is_empty() {
            out.push(std::mem::take(&mut cur));
        }
    }
    if !cur.is_empty() {
        out.push(cur);
    }
    out
}

fn extract_engram_slots(tokens: &[String]) -> Vec<(usize, f32)> {
    let mut hits: Vec<(usize, f32)> = Vec::new();
    if tokens.is_empty() {
        return hits;
    }
    // 1. Word unigrams (weight 1.0)
    for t in tokens {
        let slot = (fnv1a_u32(t.as_bytes(), 0x9E37_79B9) as usize) % ENGRAM_SLOTS;
        hits.push((slot, 1.0));
        // Character 3-grams for fuzzy / ASR robustness (weight 0.38)
        let padded = format!("^{}$", t);
        let b = padded.as_bytes();
        if b.len() >= 3 {
            for w in b.windows(3) {
                let cslot = (fnv1a_u32(w, 0x517C_C1B7) as usize) % ENGRAM_SLOTS;
                hits.push((cslot, 0.38));
            }
        }
    }
    // 2. Word bigrams (weight 1.35 — captures exact command phrases!)
    for pair in tokens.windows(2) {
        let joined = format!("{} {}", pair[0], pair[1]);
        let slot = (fnv1a_u32(joined.as_bytes(), 0x85EB_CA6B) as usize) % ENGRAM_SLOTS;
        hits.push((slot, 1.35));
    }
    // 3. Word trigrams (weight 1.55)
    for tri in tokens.windows(3) {
        let joined = format!("{} {} {}", tri[0], tri[1], tri[2]);
        let slot = (fnv1a_u32(joined.as_bytes(), 0xC2B2_AE35) as usize) % ENGRAM_SLOTS;
        hits.push((slot, 1.55));
    }
    hits
}

// ---- Model Weights (Float32 Training View) ----
struct FloatModel {
    engram_table: Vec<f32>, // [ENGRAM_SLOTS, D_MODEL]
    norm1: Vec<f32>,        // [D_MODEL]
    wq: Vec<f32>,           // [D_MODEL, D_MODEL]
    wk: Vec<f32>,           // [D_MODEL, D_MODEL]
    wv: Vec<f32>,           // [D_MODEL, D_MODEL]
    wo: Vec<f32>,           // [D_MODEL, D_MODEL]
    norm2: Vec<f32>,        // [D_MODEL]
    w_gate: Vec<f32>,       // [D_FF, D_MODEL]
    w_up: Vec<f32>,         // [D_FF, D_MODEL]
    w_down: Vec<f32>,       // [D_MODEL, D_FF]
    final_norm: Vec<f32>,   // [D_MODEL]
    w_intent: Vec<f32>,     // [INTENTS.len(), D_MODEL] -> all 29 rows used
    b_intent: Vec<f32>,     // [INTENTS.len()]
    w_conf: Vec<f32>,       // [1, D_MODEL] (stored as 64-padded row or FP32)
    b_conf: f32,
}

struct XorShift64(u64);
impl XorShift64 {
    fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        self.0 = x;
        x
    }
    fn randn(&mut self, scale: f32) -> f32 {
        let u1 = ((self.next_u64() >> 11) as f32 + 1.0) / ((1u64 << 53) as f32 + 2.0);
        let u2 = ((self.next_u64() >> 11) as f32 + 1.0) / ((1u64 << 53) as f32 + 2.0);
        (-2.0 * u1.ln()).sqrt() * (2.0 * std::f32::consts::PI * u2).cos() * scale
    }
}

impl FloatModel {
    fn new(seed: u64) -> Self {
        let mut rng = XorShift64(seed);
        let mut init = |n: usize, std: f32| -> Vec<f32> { (0..n).map(|_| rng.randn(std)).collect() };
        Self {
            // Zero-init Engram memory so unseen conversational filler hashes contribute exact 0.0 noise!
            engram_table: vec![0.0; ENGRAM_SLOTS * D_MODEL],
            norm1: vec![0.0; D_MODEL],
            wq: init(D_MODEL * D_MODEL, 0.07),
            wk: init(D_MODEL * D_MODEL, 0.07),
            wv: init(D_MODEL * D_MODEL, 0.07),
            wo: init(D_MODEL * D_MODEL, 0.05),
            norm2: vec![0.0; D_MODEL],
            w_gate: init(D_FF * D_MODEL, 0.07),
            w_up: init(D_FF * D_MODEL, 0.07),
            w_down: init(D_MODEL * D_FF, 0.05),
            final_norm: vec![0.0; D_MODEL],
            w_intent: init(INTENTS.len() * D_MODEL, 0.08),
            b_intent: vec![0.0; INTENTS.len()],
            w_conf: init(D_MODEL, 0.06),
            b_conf: 1.5,
        }
    }

    fn forward_f32(&self, tokens: &[String]) -> (Vec<f32>, f32, [f32; D_MODEL], [f32; D_FF], [f32; D_MODEL]) {
        let hits = extract_engram_slots(tokens);
        let mut h0 = [0.0f32; D_MODEL];
        if !hits.is_empty() {
            let mut wsum = 0.0f32;
            for &(slot, w) in &hits {
                wsum += w;
                let row = &self.engram_table[slot * D_MODEL..(slot + 1) * D_MODEL];
                for d in 0..D_MODEL {
                    h0[d] += row[d] * w;
                }
            }
            let inv = 1.0 / wsum.sqrt().max(1.0);
            for d in 0..D_MODEL {
                h0[d] *= inv;
            }
        }

        // Block 1: Multi-Head Self-Gated Projection + Residual
        let mut n1 = [0.0f32; D_MODEL];
        rms_norm(&h0, &self.norm1, &mut n1);
        let mut q = [0.0f32; D_MODEL];
        let mut k = [0.0f32; D_MODEL];
        let mut v = [0.0f32; D_MODEL];
        matvec_f32(&self.wq, D_MODEL, D_MODEL, &n1, &mut q);
        matvec_f32(&self.wk, D_MODEL, D_MODEL, &n1, &mut k);
        matvec_f32(&self.wv, D_MODEL, D_MODEL, &n1, &mut v);

        let mut attn_ctx = [0.0f32; D_MODEL];
        let scale = 1.0 / (HEAD_DIM as f32).sqrt();
        for hd in 0..NUM_HEADS {
            let off = hd * HEAD_DIM;
            let mut score = 0.0f32;
            for i in 0..HEAD_DIM {
                score += q[off + i] * k[off + i];
            }
            let gate = 1.0 / (1.0 + (-(score * scale)).exp());
            for i in 0..HEAD_DIM {
                attn_ctx[off + i] = v[off + i] * gate;
            }
        }
        let mut ao = [0.0f32; D_MODEL];
        matvec_f32(&self.wo, D_MODEL, D_MODEL, &attn_ctx, &mut ao);
        let mut h1 = [0.0f32; D_MODEL];
        for d in 0..D_MODEL {
            h1[d] = h0[d] + ao[d];
        }

        // Block 2: SwiGLU FFN + Residual
        let mut n2 = [0.0f32; D_MODEL];
        rms_norm(&h1, &self.norm2, &mut n2);
        let mut gate_buf = [0.0f32; D_FF];
        let mut up_buf = [0.0f32; D_FF];
        matvec_f32(&self.w_gate, D_FF, D_MODEL, &n2, &mut gate_buf);
        matvec_f32(&self.w_up, D_FF, D_MODEL, &n2, &mut up_buf);
        let mut swiglu = [0.0f32; D_FF];
        for i in 0..D_FF {
            swiglu[i] = silu(gate_buf[i]) * up_buf[i];
        }
        let mut ffn_out = [0.0f32; D_MODEL];
        matvec_f32(&self.w_down, D_MODEL, D_FF, &swiglu, &mut ffn_out);
        let mut h2 = [0.0f32; D_MODEL];
        for d in 0..D_MODEL {
            h2[d] = h1[d] + ffn_out[d];
        }

        let mut hn = [0.0f32; D_MODEL];
        rms_norm(&h2, &self.final_norm, &mut hn);

        let mut logits = vec![0.0f32; INTENTS.len()];
        matvec_f32(&self.w_intent, INTENTS.len(), D_MODEL, &hn, &mut logits);
        for i in 0..INTENTS.len() {
            logits[i] += self.b_intent[i];
        }

        let mut conf_logit = self.b_conf;
        for d in 0..D_MODEL {
            conf_logit += self.w_conf[d] * hn[d];
        }
        let probe_conf = 1.0 / (1.0 + (-conf_logit).exp());
        (logits, probe_conf, n2, swiglu, hn)
    }
}

#[inline]
fn matvec_f32(w: &[f32], rows: usize, cols: usize, x: &[f32], out: &mut [f32]) {
    for r in 0..rows {
        let row = &w[r * cols..(r + 1) * cols];
        let mut acc = 0.0f32;
        for c in 0..cols {
            acc += row[c] * x[c];
        }
        out[r] = acc;
    }
}

// ---- `.deus` Binary Container Export & Zero-Copy Mapped Inference ----
// Layout:
// [0..64]: Header (MAGIC, VERSION, ENGRAM_SLOTS, D_MODEL, D_FF, NUM_HEADS, NUM_INTENTS, num_blobs, codebook_offset, dir_offset, ...)
// [64..128]: 16 x f32 unit-sphere Lloyd-Max codebook (cb[i] = LLOYD_MAX_4BIT[i] * 0.125)
// [128..128 + N*32]: Blob directory (offset: u64, packed_len: u64, norms_offset: u64, rows: u32, cols: u32)
// [64-aligned blobs]: WH4 matrices + FP32 norm/bias vector bundle

#[repr(C)]
#[derive(Clone, Copy)]
struct BlobEntry {
    packed_off: u64,
    packed_len: u64,
    norms_off: u64,
    rows: u32,
    cols: u32,
}

fn align_up(v: usize, a: usize) -> usize {
    (v + a - 1) & !(a - 1)
}

fn export_deus_file(model: &FloatModel, path: &Path) -> io::Result<usize> {
    let matrices: [(&[f32], usize, usize); 9] = [
        (&model.engram_table, ENGRAM_SLOTS, D_MODEL), // 0
        (&model.wq, D_MODEL, D_MODEL),                // 1
        (&model.wk, D_MODEL, D_MODEL),                // 2
        (&model.wv, D_MODEL, D_MODEL),                // 3
        (&model.wo, D_MODEL, D_MODEL),                // 4
        (&model.w_gate, D_FF, D_MODEL),               // 5
        (&model.w_up, D_FF, D_MODEL),                 // 6
        (&model.w_down, D_MODEL, D_FF),               // 7
        (&model.w_intent, INTENTS.len(), D_MODEL),    // 8
    ];

    let mut small_f32: Vec<f32> = Vec::new();
    small_f32.extend_from_slice(&model.norm1);
    small_f32.extend_from_slice(&model.norm2);
    small_f32.extend_from_slice(&model.final_norm);
    small_f32.extend_from_slice(&model.b_intent);
    small_f32.extend_from_slice(&model.w_conf);
    small_f32.push(model.b_conf);

    let num_blobs = matrices.len() + 1; // +1 for small_f32 vector bundle
    let dir_off = 128usize;
    let mut cursor = align_up(dir_off + num_blobs * 32, ALIGN);

    let mut entries: Vec<BlobEntry> = Vec::with_capacity(num_blobs);
    let mut payload: Vec<u8> = Vec::new();

    let base_cursor = cursor;
    for &(w, rows, cols) in &matrices {
        let (packed, norms) = quantize_wh4(w, rows, cols);
        let p_off = cursor;
        let p_len = packed.len();
        payload.resize(p_off - base_cursor, 0);
        payload.extend_from_slice(&packed);
        cursor = align_up(p_off + p_len, ALIGN);

        let n_off = cursor;
        let n_bytes = norms.len() * 4;
        payload.resize(n_off - base_cursor, 0);
        for &nv in &norms {
            payload.extend_from_slice(&nv.to_le_bytes());
        }
        cursor = align_up(n_off + n_bytes, ALIGN);

        entries.push(BlobEntry {
            packed_off: p_off as u64,
            packed_len: p_len as u64,
            norms_off: n_off as u64,
            rows: rows as u32,
            cols: cols as u32,
        });
    }

    // Final entry: small_f32 vectors
    let s_off = cursor;
    let s_len = small_f32.len() * 4;
    payload.resize(s_off - base_cursor, 0);
    for &sv in &small_f32 {
        payload.extend_from_slice(&sv.to_le_bytes());
    }
    entries.push(BlobEntry {
        packed_off: s_off as u64,
        packed_len: s_len as u64,
        norms_off: 0,
        rows: small_f32.len() as u32,
        cols: 1,
    });

    let mut out: Vec<u8> = Vec::with_capacity(base_cursor + payload.len());
    // 64-byte header
    let hdr_u32: [u32; 16] = [
        MAGIC,
        FORMAT_VERSION,
        ENGRAM_SLOTS as u32,
        D_MODEL as u32,
        D_FF as u32,
        NUM_HEADS as u32,
        INTENTS.len() as u32,
        num_blobs as u32,
        64,               // codebook offset
        dir_off as u32,   // directory offset
        GROUP as u32,
        4,                // bits = 4 (WH4)
        0, 0, 0, 0,
    ];
    for &u in &hdr_u32 {
        out.extend_from_slice(&u.to_le_bytes());
    }
    // 64-byte unit-sphere codebook
    for &c in &LLOYD_MAX_4BIT {
        out.extend_from_slice(&(c * 0.125f32).to_le_bytes());
    }
    // Directory
    for e in &entries {
        out.extend_from_slice(&e.packed_off.to_le_bytes());
        out.extend_from_slice(&e.packed_len.to_le_bytes());
        out.extend_from_slice(&e.norms_off.to_le_bytes());
        out.extend_from_slice(&e.rows.to_le_bytes());
        out.extend_from_slice(&e.cols.to_le_bytes());
    }
    out.resize(base_cursor, 0);
    out.extend_from_slice(&payload);

    let mut f = File::create(path)?;
    f.write_all(&out)?;
    Ok(out.len())
}

struct MappedEngine {
    #[cfg(windows)]
    _mmap: Option<win_mmap::MappedFile>,
    fallback_buf: Vec<u8>,
}

impl MappedEngine {
    fn load(path: &Path) -> io::Result<Self> {
        let f = File::open(path)?;
        #[cfg(windows)]
        {
            if let Ok(m) = win_mmap::MappedFile::open(f) {
                let engine = Self { _mmap: Some(m), fallback_buf: Vec::new() };
                engine.validate()?;
                return Ok(engine);
            }
        }
        let mut f2 = File::open(path)?;
        let mut buf = Vec::new();
        f2.read_to_end(&mut buf)?;
        let engine = Self {
            #[cfg(windows)]
            _mmap: None,
            fallback_buf: buf,
        };
        engine.validate()?;
        Ok(engine)
    }

    fn bytes(&self) -> &[u8] {
        #[cfg(windows)]
        if let Some(ref m) = self._mmap {
            return m.as_slice();
        }
        &self.fallback_buf
    }

    fn read_u32(b: &[u8], off: usize) -> u32 {
        u32::from_le_bytes([b[off], b[off + 1], b[off + 2], b[off + 3]])
    }
    fn read_u64(b: &[u8], off: usize) -> u64 {
        u64::from_le_bytes([
            b[off], b[off + 1], b[off + 2], b[off + 3],
            b[off + 4], b[off + 5], b[off + 6], b[off + 7],
        ])
    }
    fn f32_slice<'a>(b: &'a [u8], off: usize, count: usize) -> &'a [f32] {
        unsafe { slice::from_raw_parts(b.as_ptr().add(off) as *const f32, count) }
    }

    fn validate(&self) -> io::Result<()> {
        let b = self.bytes();
        if b.len() < 256 || Self::read_u32(b, 0) != MAGIC || Self::read_u32(b, 4) != FORMAT_VERSION {
            return Err(io::Error::new(io::ErrorKind::InvalidData, "invalid .deus header"));
        }
        // Intent-count guard: a model trained against a different INTENTS layout would
        // mis-slice the bias / confidence bundle, so refuse it loudly instead of guessing.
        let file_intents = Self::read_u32(b, 24);
        if file_intents != INTENTS.len() as u32 {
            return Err(io::Error::new(
                io::ErrorKind::InvalidData,
                format!(
                    ".deus intent-count mismatch: file has {}, binary expects {} (retrain required)",
                    file_intents,
                    INTENTS.len()
                ),
            ));
        }
        Ok(())
    }

    fn entry(&self, idx: usize) -> BlobEntry {
        let b = self.bytes();
        let off = 128 + idx * 32;
        BlobEntry {
            packed_off: Self::read_u64(b, off),
            packed_len: Self::read_u64(b, off + 8),
            norms_off: Self::read_u64(b, off + 16),
            rows: Self::read_u32(b, off + 24),
            cols: Self::read_u32(b, off + 28),
        }
    }

    fn infer(&self, utterance: &str) -> (usize, f32, Vec<String>) {
        let b = self.bytes();
        let mut cb = [0.0f32; 16];
        cb.copy_from_slice(Self::f32_slice(b, 64, 16));

        let small_e = self.entry(9);
        let small = Self::f32_slice(b, small_e.packed_off as usize, small_e.rows as usize);
        let norm1 = &small[0..D_MODEL];
        let norm2 = &small[D_MODEL..2 * D_MODEL];
        let final_norm = &small[2 * D_MODEL..3 * D_MODEL];
        let b_intent = &small[3 * D_MODEL..3 * D_MODEL + INTENTS.len()];
        let w_conf = &small[3 * D_MODEL + INTENTS.len()..4 * D_MODEL + INTENTS.len()];
        let b_conf = small[4 * D_MODEL + INTENTS.len()];

        let tokens = tokenize_words(utterance);
        let hits = extract_engram_slots(&tokens);

        // Reconstruct only the active Engram rows via H_64 butterfly (O(hits) instead of O(4096)!)
        let eng_e = self.entry(0);
        let eng_packed = &b[eng_e.packed_off as usize..(eng_e.packed_off + eng_e.packed_len) as usize];
        let eng_norms = Self::f32_slice(b, eng_e.norms_off as usize, ENGRAM_SLOTS * (D_MODEL / GROUP));

        let mut h0 = [0.0f32; D_MODEL];
        if !hits.is_empty() {
            let mut wsum = 0.0f32;
            let groups = D_MODEL / GROUP;
            for &(slot, weight) in &hits {
                wsum += weight;
                for g in 0..groups {
                    let norm = eng_norms[slot * groups + g];
                    let p_base = (slot * D_MODEL + g * GROUP) / 2;
                    let mut blk = [0.0f32; GROUP];
                    for k in 0..(GROUP / 2) {
                        let byte = eng_packed[p_base + k];
                        blk[2 * k] = cb[(byte & 0x0F) as usize] * norm;
                        blk[2 * k + 1] = cb[(byte >> 4) as usize] * norm;
                    }
                    fwht64_inplace(&mut blk);
                    for i in 0..GROUP {
                        h0[g * GROUP + i] += blk[i] * weight;
                    }
                }
            }
            let inv = 1.0 / wsum.sqrt().max(1.0);
            for d in 0..D_MODEL {
                h0[d] *= inv;
            }
        }

        let run_wh4 = |blob_idx: usize, input: &[f32], output: &mut [f32]| {
            let e = self.entry(blob_idx);
            let p = &b[e.packed_off as usize..(e.packed_off + e.packed_len) as usize];
            let n = Self::f32_slice(b, e.norms_off as usize, (e.rows as usize) * (e.cols as usize / GROUP));
            wh4_matvec(p, n, &cb, e.rows as usize, e.cols as usize, input, output);
        };

        let mut n1 = [0.0f32; D_MODEL];
        rms_norm(&h0, norm1, &mut n1);
        let mut q = [0.0f32; D_MODEL];
        let mut k = [0.0f32; D_MODEL];
        let mut v = [0.0f32; D_MODEL];
        run_wh4(1, &n1, &mut q);
        run_wh4(2, &n1, &mut k);
        run_wh4(3, &n1, &mut v);

        let mut attn_ctx = [0.0f32; D_MODEL];
        let scale = 1.0 / (HEAD_DIM as f32).sqrt();
        for hd in 0..NUM_HEADS {
            let off = hd * HEAD_DIM;
            let mut score = 0.0f32;
            for i in 0..HEAD_DIM {
                score += q[off + i] * k[off + i];
            }
            let gate = 1.0 / (1.0 + (-(score * scale)).exp());
            for i in 0..HEAD_DIM {
                attn_ctx[off + i] = v[off + i] * gate;
            }
        }
        let mut ao = [0.0f32; D_MODEL];
        run_wh4(4, &attn_ctx, &mut ao);
        let mut h1 = [0.0f32; D_MODEL];
        for d in 0..D_MODEL {
            h1[d] = h0[d] + ao[d];
        }

        let mut n2 = [0.0f32; D_MODEL];
        rms_norm(&h1, norm2, &mut n2);
        let mut gate_buf = [0.0f32; D_FF];
        let mut up_buf = [0.0f32; D_FF];
        run_wh4(5, &n2, &mut gate_buf);
        run_wh4(6, &n2, &mut up_buf);
        let mut swiglu = [0.0f32; D_FF];
        for i in 0..D_FF {
            swiglu[i] = silu(gate_buf[i]) * up_buf[i];
        }
        let mut ffn_out = [0.0f32; D_MODEL];
        run_wh4(7, &swiglu, &mut ffn_out);
        let mut h2 = [0.0f32; D_MODEL];
        for d in 0..D_MODEL {
            h2[d] = h1[d] + ffn_out[d];
        }

        let mut hn = [0.0f32; D_MODEL];
        rms_norm(&h2, final_norm, &mut hn);
        let mut logits = vec![0.0f32; INTENTS.len()];
        run_wh4(8, &hn, &mut logits);
        for i in 0..INTENTS.len() {
            logits[i] += b_intent[i];
        }

        // Softmax + Confidence probe fusion
        let mut max_l = f32::NEG_INFINITY;
        let mut best_idx = 0usize;
        for (i, &l) in logits.iter().enumerate() {
            if l > max_l {
                max_l = l;
                best_idx = i;
            }
        }
        let mut exp_sum = 0.0f32;
        for &l in &logits {
            exp_sum += (l - max_l).exp();
        }
        let top_prob = 1.0 / exp_sum;

        let mut conf_logit = b_conf;
        for d in 0..D_MODEL {
            conf_logit += w_conf[d] * hn[d];
        }
        let probe = 1.0 / (1.0 + (-conf_logit).exp());
        let calibrated_conf = (0.72 * top_prob + 0.28 * probe).clamp(0.0, 1.0);
        (best_idx, calibrated_conf, tokens)
    }
}

// ---- Deterministic Grammar, Slot & Safety Pre/Post-Filter ----
fn json_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 4);
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {}
            c => out.push(c),
        }
    }
    out
}

// "Free" can describe capacity. Require a command, never classifier
// confidence alone, before permitting a working-set trim.
fn explicit_trim(tokens: &[String]) -> bool {
    let words: Vec<_> = tokens.iter().map(|s| s.trim_end_matches('.')).collect();
    let mut cmd = words.as_slice();
    if let ["can" | "could" | "would" | "will", "you", rest @ ..] = cmd {
        cmd = rest;
    }
    if let ["please", rest @ ..] = cmd {
        cmd = rest;
    }
    let [verb, rest @ ..] = cmd else { return false };
    if !matches!(*verb, "trim" | "clean" | "reclaim" | "purge" | "flush" | "optimize" | "reduce" | "free") {
        return false;
    }
    // Bare "free memory" / "free RAM?" are ambiguous. "Free up RAM",
    // "free memory now" and explicit polite requests remain commands.
    if *verb == "free" && !rest.contains(&"up") && !rest.contains(&"now")
        && !words.contains(&"please") && !words.contains(&"you") {
        return false;
    }
    let mut rest = rest;
    while let ["up" | "the" | "my" | "some" | "all" | "idle" | "background" | "app" | "system", tail @ ..] = rest {
        rest = tail;
    }
    match rest {
        ["ram" | "memory", "usage", tail @ ..] if *verb == "reduce" =>
            tail.iter().all(|w| matches!(*w, "please" | "now")),
        ["ram" | "memory", tail @ ..] | ["working", "set" | "sets", tail @ ..] =>
            tail.iter().all(|w| matches!(*w, "please" | "now")),
        _ => false,
    }
}

fn memory_question(tokens: &[String]) -> bool {
    let has = |list: &[&str]| tokens.iter().any(|t| list.contains(&t.trim_end_matches('.')));
    has(&["ram", "memory", "vram"])
        && !has(&["alert", "notify", "slots", "lighting", "leaks", "leak", "sort", "processes"])
        && (has(&["free", "available", "remaining", "left", "much", "usage", "used", "capacity",
                  "total", "state", "status", "headroom", "percent", "percentage"])
            || tokens.len() == 1)
}

fn route_command(engine: &MappedEngine, raw_input: &str) -> String {
    let t0 = Instant::now();
    // Strip optional wake words cleanly ("ancilla", "deus", "hey deus", "brain slayer", "computer")
    let trimmed = raw_input.trim();
    let raw_tokens = tokenize_words(trimmed);
    if raw_tokens.is_empty() {
        return "{\"ok\":false,\"decision\":\"NOOP\",\"reason\":\"empty utterance\"}".to_string();
    }

    let mut start_idx = 0usize;
    if matches!(raw_tokens[0].as_str(), "hey" | "yo" | "ok" | "okay") && raw_tokens.len() > 1 {
        start_idx = 1;
    }
    if start_idx < raw_tokens.len() && matches!(raw_tokens[start_idx].as_str(), "ancilla" | "deus" | "brainslayer" | "computer") {
        start_idx += 1;
    } else if start_idx + 1 < raw_tokens.len() && raw_tokens[start_idx] == "brain" && raw_tokens[start_idx + 1] == "slayer" {
        start_idx += 2;
    }
    let clean_tokens = if start_idx < raw_tokens.len() { &raw_tokens[start_idx..] } else { &raw_tokens[..] };
    let clean_query = clean_tokens.join(" ");

    // 1. Deterministic Negation / Cancel Safety Latch (<0.01 ms)
    let has_negation = clean_tokens
        .windows(2)
        .any(|w| (w[0] == "do" && w[1] == "not") || (w[0] == "please" && w[1] == "dont"))
        || clean_tokens
            .iter()
            .any(|w| matches!(w.as_str(), "dont" | "never" | "cancel" | "abort" | "wont" | "cant"));
    if has_negation {
        let us = t0.elapsed().as_micros();
        return format!(
            "{{\"ok\":true,\"decision\":\"BLOCKED_NEGATION\",\"intent\":\"none\",\"confidence\":1.0,\"latency_us\":{},\"message\":\"Command cancelled by negation safety guard.\"}}",
            us
        );
    }

    // 2. Neural WH4 + Engram Forward Pass
    let (mut intent_idx, mut conf, _) = engine.infer(&clean_query);

    // 3. Deterministic Slot Extraction & Bounds Verification (Eliminates Needle-style silent stripping!)
    let mut target_proc = String::new();
    let mut target_pid: Option<u32> = None;
    let mut number_val: Option<f32> = None;
    let mut theme = String::new();
    let mut light_fx = String::new();
    let mut light_hex = String::new();
    let mut light_zone = "all".to_string();
    let mut sort_by = String::new();
    let mut priority = String::new();
    let mut fan_preset = String::new();
    let mut graph_mode = String::new();
    let mut ui_toggle = String::new();
    let mut sensor_device = String::new();
    // v2 slots: stance (set_stance) + autopilot direction (toggle_autopilot).
    // Schema extension only — all 13 original slot keys are preserved verbatim.
    let mut stance = String::new();
    let mut autopilot = String::new();
    let mut out_of_bounds_err: Option<String> = None;

    for (i, tok) in clean_tokens.iter().enumerate() {
        if tok == "pid" && i + 1 < clean_tokens.len() {
            if let Ok(p) = clean_tokens[i + 1].parse::<u32>() {
                target_pid = Some(p);
            }
        }
        if number_val.is_none() {
            let stripped = tok.trim_end_matches('%').trim_end_matches('c').trim_end_matches('f');
            if let Ok(v) = stripped.parse::<f32>() {
                if Some(v as u32) != target_pid {
                    number_val = Some(v);
                }
            }
        }
    }

    // Theme slot
    if clean_query.contains("forerunner") || clean_query.contains("halo") || clean_query.contains("brainslayer") {
        theme = "brainslayer".into();
    } else if clean_query.contains("cyber metal") || clean_query.contains("cybermetal") || clean_query.contains("neon punk") || clean_query.contains("cyberpunk") {
        theme = "cybermetal".into();
    } else if clean_query.contains("cryo") || clean_query.contains("venom") || clean_query.contains("sub zero") || clean_query.contains("sub-zero") {
        theme = "cryocore".into();
    } else if clean_query.contains("hellforge") || clean_query.contains("thrash") || clean_query.contains("heavy metal") {
        theme = "hellforge".into();
    } else if clean_query.contains("synth") || clean_query.contains("overdrive") || clean_query.contains("outrun") {
        theme = "synthwave".into();
    } else if clean_query.contains("thermal sync") || clean_query.contains("thermalsync") {
        theme = "thermalsync".into();
    }

    // Lighting slots
    if clean_query.contains("thermal overdrive") || (clean_query.contains("lighting") && clean_query.contains("thermal")) {
        light_fx = "thermal".into();
    } else if clean_query.contains("load reactive") {
        light_fx = "load".into();
    } else if clean_query.contains("pulse") {
        light_fx = "pulse".into();
    } else if clean_query.contains("dual tone") || clean_query.contains("dualtone") {
        light_fx = "dualtone".into();
    } else if clean_query.contains("static") {
        light_fx = "static".into();
    }
    for (word, hex) in [
        ("azure", "#58d5ff"), ("blue", "#58d5ff"), ("cyan", "#00f0ff"),
        ("gold", "#ffaa33"), ("amber", "#ffaa33"), ("orange", "#ff8800"),
        ("crimson", "#ff2a6d"), ("red", "#ff2a55"), ("pink", "#ff3df0"), ("magenta", "#ff3df0"),
        ("violet", "#8c7bff"), ("purple", "#8c7bff"), ("indigo", "#8c7bff"),
        ("emerald", "#00ff88"), ("green", "#00ff88"), ("aqua", "#2ef2c8"), ("teal", "#2ef2c8"),
    ] {
        if clean_tokens.iter().any(|t| t == word) {
            light_hex = hex.into();
            break;
        }
    }
    if clean_tokens.iter().any(|t| t == "cpu") {
        light_zone = "cpu".into();
        sensor_device = "CPU".into();
    } else if clean_tokens.iter().any(|t| t == "gpu" || t == "rtx") {
        light_zone = "gpu".into();
        sensor_device = "GPU".into();
    } else if clean_tokens.iter().any(|t| t == "ram" || t == "ddr5" || t == "dimm" || t == "memory") {
        light_zone = "ram".into();
        sensor_device = "Memory".into();
    }

    // Process sort / priority / fan / graph / toggle slots
    if clean_tokens.iter().any(|t| matches!(t.as_str(), "ram" | "memory")) {
        sort_by = "ram_bytes".into();
    } else if clean_tokens.iter().any(|t| t == "kernel") {
        sort_by = "kernel_percent".into();
    } else if clean_tokens.iter().any(|t| t == "name") {
        sort_by = "name".into();
    } else if clean_tokens.iter().any(|t| t == "cpu") {
        sort_by = "cpu_percent".into();
    }

    if clean_query.contains("below normal") || clean_tokens.iter().any(|t| matches!(t.as_str(), "throttle" | "lower" | "deprioritize" | "background")) {
        priority = "below_normal".into();
    } else if clean_query.contains("high") || clean_query.contains("above normal") || clean_tokens.iter().any(|t| matches!(t.as_str(), "boost" | "prioritize")) {
        priority = "above_normal".into();
    } else if clean_tokens.iter().any(|t| t == "normal") {
        priority = "normal".into();
    }

    if clean_query.contains("full blast") || clean_query.contains("full speed") || clean_query.contains("max fan") {
        fan_preset = "Full Blast".into();
    } else if clean_tokens.iter().any(|t| t == "turbo") {
        fan_preset = "Turbo".into();
    } else if clean_tokens.iter().any(|t| matches!(t.as_str(), "regular" | "standard" | "quiet")) {
        fan_preset = "Regular".into();
    }

    if clean_query.contains("logical") || clean_query.contains("all cores") || clean_query.contains("32 cores") || clean_query.contains("threads") || clean_query.contains("every core") {
        graph_mode = "logical".into();
    } else if clean_query.contains("overall") || clean_query.contains("single graph") || clean_query.contains("aggregate") {
        graph_mode = "overall".into();
    }

    if clean_query.contains("sidebar") || clean_query.contains("menu") || clean_query.contains("rail") {
        ui_toggle = if clean_query.contains("expand") || clean_query.contains("open") || clean_query.contains("show") {
            "sidebar_expand".into()
        } else if clean_query.contains("collapse") || clean_query.contains("hide") {
            "sidebar_collapse".into()
        } else {
            "sidebar_toggle".into()
        };
    } else if clean_query.contains("bench") || clean_query.contains("0-fx") || clean_query.contains("zero fx") || clean_query.contains("zero overhead") {
        ui_toggle = if clean_query.contains("off") || clean_query.contains("disable") { "bench_off".into() } else { "bench_toggle".into() };
    } else if clean_query.contains("3d rig") || clean_query.contains("cyber rig") || clean_query.contains("schematic") {
        ui_toggle = "rig_toggle".into();
    }

    // Guardrail disambiguation overrides when explicit high-certainty domain slots are present
    let has_frozen_kw = clean_query.contains("not responding")
        || clean_tokens
            .iter()
            .any(|t| matches!(t.as_str(), "frozen" | "stuck" | "hung" | "unresponsive"));
    let has_kill_kw = clean_tokens
        .iter()
        .any(|t| matches!(t.as_str(), "kill" | "close" | "terminate" | "end" | "nuke" | "clear" | "fix" | "quit"));
    let has_scan_kw = clean_tokens
        .iter()
        .any(|t| matches!(t.as_str(), "check" | "scan" | "are" | "list" | "find" | "detect" | "who"));

    // ---- v2 intent triggers (deterministic keyword guardrails) ----
    // Ordering matters inside the chain below:
    //  * restore_baseline is checked BEFORE set_stance because "restore stock
    //    base state" also mentions "base state";
    //  * scan_anomalies is checked BEFORE the graph/fan/trim guardrails because
    //    "any runaway threads" leaks into graph_mode via the "threads" keyword
    //    and would otherwise be hijacked by set_cpu_graph.
    let v2_restore = clean_tokens
        .iter()
        .any(|t| matches!(t.as_str(), "restore" | "revert" | "undo" | "baseline" | "stock"));
    let v2_stance = clean_tokens.iter().any(|t| t == "stance")
        || clean_tokens.iter().any(|t| t == "state")
        || clean_query.contains("base state");
    let v2_autopilot = clean_tokens.iter().any(|t| t == "autopilot")
        || (clean_tokens.iter().any(|t| t == "auto")
            && clean_tokens
                .iter()
                .any(|t| matches!(t.as_str(), "tuner" | "tuning")));
    let v2_stutter = clean_tokens.iter().any(|t| {
        matches!(
            t.as_str(),
            "stutter" | "stutters" | "stuttered" | "stuttering" | "hitch" | "hitched" | "hitches"
                | "hitching" | "jank" | "janky"
        )
    }) || clean_query.contains("lag spike")
        || clean_query.contains("lag spikes")
        || clean_query.contains("flight recorder")
        || clean_query.contains("black box");
    let v2_anomaly = clean_tokens.iter().any(|t| {
        matches!(
            t.as_str(),
            "leak" | "leaks" | "livelock" | "livelocks" | "runaway" | "anomaly" | "anomalies"
        )
    }) || clean_query.contains("memory leak");
    let v2_xray = clean_tokens.iter().any(|t| {
        matches!(t.as_str(), "xray" | "xraying" | "inspect" | "inspecting" | "inspection")
    }) || clean_query.contains("safe to kill")
        || clean_query.contains("safe to terminate");

    let trim_requested = explicit_trim(clean_tokens);
    let memory_status = !trim_requested && memory_question(clean_tokens);
    if memory_status {
        // Reuse the read-only diagnostics path during slot extraction.
        // The derived intent below keeps the 29-class model compatible.
        intent_idx = 6;
        conf = 1.0;
    } else if clean_tokens.iter().any(|t| matches!(t.as_str(), "explorer" | "explorer.exe" | "taskbar"))
        && clean_tokens
            .iter()
            .any(|t| matches!(t.as_str(), "restart" | "reload" | "reset" | "fix" | "bounce"))
    {
        intent_idx = 5;
        conf = conf.max(0.95);
    } else if v2_restore {
        intent_idx = 23; // restore_baseline
        conf = conf.max(0.95);
    } else if v2_stance {
        intent_idx = 22; // set_stance
        conf = conf.max(0.95);
    } else if v2_autopilot {
        intent_idx = 24; // toggle_autopilot
        conf = conf.max(0.95);
    } else if v2_stutter {
        intent_idx = 25; // why_stutter
        conf = conf.max(0.95);
    } else if v2_anomaly {
        intent_idx = 26; // scan_anomalies
        conf = conf.max(0.95);
    } else if v2_xray {
        intent_idx = 27; // xray_process
        conf = conf.max(0.95);
    } else if has_frozen_kw && has_kill_kw {
        intent_idx = 0;
        conf = conf.max(0.95);
    } else if has_frozen_kw && has_scan_kw && !has_kill_kw {
        intent_idx = 1;
        conf = conf.max(0.93);
    } else if trim_requested {
        intent_idx = 3;
        conf = conf.max(0.95);
    } else if clean_tokens.iter().any(|t| matches!(t.as_str(), "alert" | "notify"))
        || (clean_tokens.iter().any(|t| matches!(t.as_str(), "export" | "download")) && clean_tokens.iter().any(|t| t == "csv"))
    {
        intent_idx = 21;
        conf = conf.max(0.93);
    } else if !fan_preset.is_empty() && clean_tokens.iter().any(|t| matches!(t.as_str(), "fan" | "fans" | "cooling")) {
        intent_idx = 20;
        conf = conf.max(0.93);
    } else if !graph_mode.is_empty() && clean_tokens.iter().any(|t| matches!(t.as_str(), "core" | "cores" | "logical" | "cpu" | "graph" | "threads")) {
        intent_idx = 18;
        conf = conf.max(0.93);
    } else if !ui_toggle.is_empty() {
        intent_idx = 19;
        conf = conf.max(0.93);
    } else if !theme.is_empty() && clean_tokens.iter().any(|t| matches!(t.as_str(), "theme" | "skin" | "mode" | "palette" | "switch" | "use")) {
        intent_idx = 16;
        conf = conf.max(0.94);
    } else if (!light_hex.is_empty() || !light_fx.is_empty())
        && (clean_tokens.iter().any(|t| matches!(t.as_str(), "light" | "lights" | "lighting" | "rgb" | "led" | "rig" | "chassis" | "glow" | "color" | "block"))
            || !light_fx.is_empty())
    {
        intent_idx = 17;
        conf = conf.max(0.93);
    }

    // ---- v2 slot extraction (intent-gated; runs AFTER final disambiguation) ----
    // stance: dedicated slot, values "apex" / "balanced" / "cryo" (matches the
    // service-side apply_stance vocabulary). autopilot: dedicated slot, values
    // "enable" / "disable"; empty string = bare mention (service defaults ON).
    if INTENTS[intent_idx] == "set_stance" {
        let has_tok = |words: &[&str]| clean_tokens.iter().any(|t| words.contains(&t.as_str()));
        if has_tok(&["apex", "max", "performance", "gaming", "latency", "ultra", "peak", "full"]) {
            stance = "apex".into();
        } else if has_tok(&["balanced", "balance", "equilibrium", "middle", "moderate"]) {
            stance = "balanced".into();
        } else if has_tok(&["cryo", "cool", "quiet", "efficiency", "efficient", "whisper", "silent", "chill", "frost"]) {
            stance = "cryo".into();
        } else {
            // Substring fallback for merged spellings ("cryocore stance" etc.)
            for s in ["apex", "balanced", "cryo"] {
                if clean_query.contains(s) {
                    stance = s.into();
                    break;
                }
            }
        }
    }
    if INTENTS[intent_idx] == "toggle_autopilot" {
        // Direction words checked disable-first so "turn off" never reads as "on".
        if clean_tokens
            .iter()
            .any(|t| matches!(t.as_str(), "disable" | "deactivate" | "stop" | "off" | "halt" | "cancel"))
        {
            autopilot = "disable".into();
        } else if clean_tokens
            .iter()
            .any(|t| matches!(t.as_str(), "enable" | "activate" | "start" | "on" | "begin" | "resume"))
        {
            autopilot = "enable".into();
        }
    }

    // Extract target application/process name AFTER final intent disambiguation
    let stop_words = [
        "kill", "end", "terminate", "close", "force", "quit", "stop", "process", "app", "application",
        "program", "task", "the", "a", "an", "named", "called", "pid", "please", "now", "immediately",
        "throttle", "boost", "lower", "set", "priority", "of", "for", "to", "below", "above", "normal",
        "high", "low", "filter", "processes", "by", "find", "search", "stuck", "frozen", "unresponsive",
        "cpu", "ram", "memory", "kernel", "name", "sort", "show", "open", "list", "go", "tab", "top",
        "running", "my", "right",
    ];
    if matches!(INTENTS[intent_idx], "kill_process" | "set_priority" | "nav_processes") {
        for tok in clean_tokens {
            if !stop_words.contains(&tok.as_str()) && tok.parse::<u32>().is_err() {
                target_proc = tok.clone();
                break;
            }
        }
    } else if INTENTS[intent_idx] == "xray_process" {
        // Question-form tolerant stopword set: "what is basalt" -> basalt,
        // "is wmiprvse safe to kill" -> wmiprvse, "inspect pid 4120" -> pid slot only.
        let xray_stop = [
            "xray", "xraying", "inspect", "inspecting", "inspection", "what", "is", "are", "was",
            "that", "this", "the", "a", "an", "process", "app", "application", "program", "task",
            "named", "called", "pid", "safe", "to", "kill", "terminate", "end", "close", "my",
            "just", "now", "please", "running", "do", "does", "did", "report",
        ];
        for tok in clean_tokens {
            if !xray_stop.contains(&tok.as_str()) && tok.parse::<u32>().is_err() {
                target_proc = tok.clone();
                break;
            }
        }
    }

    let intent = match INTENTS[intent_idx] {
        "diagnose_pc" if memory_status => "memory_status",
        "trim_memory" if !trim_requested => "unknown",
        other => other,
    };
    if intent == "unknown" {
        let us = t0.elapsed().as_micros();
        return format!(
            "{{\"ok\":false,\"decision\":\"LOW_CONFIDENCE\",\"intent\":\"unknown\",\"confidence\":{:.4},\"latency_us\":{},\"message\":\"Unrecognized or ambient speech ignored.\"}}",
            (1.0 - conf).clamp(0.05, 0.39),
            us
        );
    }

    // Bounds validation (Fixes Needle 3's silent out-of-range stripping!)
    if intent == "set_alert" {
        if let Some(v) = number_val {
            if !(1.0..=125.0).contains(&v) {
                out_of_bounds_err = Some(format!("Threshold {} is outside safe sensor alert bounds (1..125).", v));
            }
        }
    }
    if intent == "set_lighting" && clean_query.contains("intensity") {
        if let Some(v) = number_val {
            if !(10.0..=140.0).contains(&v) {
                out_of_bounds_err = Some(format!("Lighting intensity {}% is outside valid bounds (10%..140%).", v));
            }
        }
    }

    // Critical Windows OS Process Protection Denylist
    if intent == "kill_process" && !target_proc.is_empty() {
        let base_proc = target_proc.trim_end_matches(".exe").to_ascii_lowercase();
        if PROTECTED_PROCS.iter().any(|p| p.eq_ignore_ascii_case(&base_proc)) {
            let us = t0.elapsed().as_micros();
            return format!(
                "{{\"ok\":false,\"decision\":\"BLOCKED_PROTECTED_PROCESS\",\"intent\":\"kill_process\",\"target_process\":\"{}\",\"confidence\":{:.4},\"latency_us\":{},\"message\":\"Refused: '{}' is a protected Windows / Deus core process.\"}}",
                json_escape(&target_proc), conf, us, json_escape(&target_proc)
            );
        }
    }

    if let Some(err) = out_of_bounds_err {
        let us = t0.elapsed().as_micros();
        return format!(
            "{{\"ok\":false,\"decision\":\"BLOCKED_OUT_OF_BOUNDS\",\"intent\":\"{}\",\"confidence\":{:.4},\"latency_us\":{},\"message\":\"{}\"}}",
            intent, conf, us, json_escape(&err)
        );
    }

    let decision = if conf >= 0.42 { "EXECUTE" } else { "LOW_CONFIDENCE" };
    let us = t0.elapsed().as_micros();
    // Slot schema: the original 13 keys are preserved verbatim (order + names);
    // "stance" and "autopilot" are additive v2 keys for set_stance / toggle_autopilot.
    format!(
        "{{\"ok\":{},\"decision\":\"{}\",\"intent\":\"{}\",\"confidence\":{:.4},\"latency_us\":{},\"slots\":{{\"target_process\":\"{}\",\"target_pid\":{},\"number\":{},\"theme\":\"{}\",\"light_effect\":\"{}\",\"light_hex\":\"{}\",\"light_zone\":\"{}\",\"sort_by\":\"{}\",\"priority\":\"{}\",\"fan_preset\":\"{}\",\"graph_mode\":\"{}\",\"ui_toggle\":\"{}\",\"sensor_device\":\"{}\",\"stance\":\"{}\",\"autopilot\":\"{}\"}}}}",
        decision == "EXECUTE",
        decision,
        intent,
        conf,
        us,
        json_escape(&target_proc),
        target_pid.map(|v| v.to_string()).unwrap_or_else(|| "null".into()),
        number_val.map(|v| format!("{:.2}", v)).unwrap_or_else(|| "null".into()),
        theme,
        light_fx,
        light_hex,
        light_zone,
        sort_by,
        priority,
        fan_preset,
        graph_mode,
        ui_toggle,
        sensor_device,
        stance,
        autopilot,
    )
}

// ---- Built-In Domain Training Corpus & Fast CPU Trainer ----
fn training_corpus() -> Vec<(usize, &'static str)> {
    vec![
        // 0: kill_frozen
        (0, "kill frozen apps"), (0, "kill all frozen applications"), (0, "close stuck programs"),
        (0, "terminate unresponsive windows"), (0, "kill not responding apps"), (0, "end frozen tasks"),
        (0, "fix frozen apps"), (0, "close anything that is frozen"), (0, "nuke stuck windows"),
        (0, "clear hung applications"), (0, "kill hung windows now"), (0, "terminate stuck apps"),
        // 1: scan_frozen
        (1, "check for frozen apps"), (1, "are any apps frozen"), (1, "scan for stuck windows"),
        (1, "find unresponsive programs"), (1, "list hung applications"), (1, "check stuck tasks"),
        (1, "detect frozen windows"), (1, "who is not responding"),
        // 2: kill_process
        (2, "kill notepad"), (2, "close notepad"), (2, "terminate chrome"), (2, "end process pid 4120"),
        (2, "force quit discord"), (2, "kill calculator"), (2, "stop process blender"),
        (2, "close application vlc"), (2, "end task msedge"), (2, "kill pid 9800"),
        (2, "terminate spotify"), (2, "force close steam"),
        // 3: trim_memory
        (3, "clean memory"), (3, "free up ram"), (3, "trim working sets"), (3, "clean background ram"),
        (3, "optimize memory"), (3, "reclaim ram"), (3, "flush background app memory"),
        (3, "reduce ram usage"), (3, "purge idle memory"), (3, "free memory now"),
        // 4: set_priority
        (4, "throttle chrome"), (4, "set basalt priority to below normal"), (4, "boost halo priority"),
        (4, "lower priority of discord"), (4, "deprioritize background app"), (4, "set pid 3000 priority high"),
        (4, "prioritize blender"), (4, "throttle steam"),
        // 5: restart_explorer
        (5, "restart explorer"), (5, "restart windows explorer"), (5, "fix frozen taskbar"),
        (5, "reload explorer shell"), (5, "bounce windows explorer"), (5, "reset taskbar"),
        // 6: diagnose_pc
        (6, "diagnose pc"), (6, "status report"), (6, "whats slowing down my pc"),
        (6, "what is eating my ram"), (6, "what is using my gpu"), (6, "system health check"),
        (6, "bottleneck report"), (6, "analyze system performance"), (6, "why is my computer hot"),
        (6, "check vram hogs"), (6, "run pc diagnostics"), (6, "give me a tactical sitrep"),
        // 7: nav_performance
        (7, "go to performance"), (7, "open performance dashboard"), (7, "show performance"),
        (7, "back to main dashboard"), (7, "telemetry overview"), (7, "home screen"),
        // 8: nav_processes
        (8, "show processes"), (8, "open processes tab"), (8, "sort processes by memory"),
        (8, "sort processes by cpu"), (8, "list running processes"), (8, "filter processes by python"),
        (8, "go to process list"), (8, "show top memory processes"),
        // 9: nav_specs
        (9, "open cpu z"), (9, "show hardware specifications"), (9, "open gpu z specs"),
        (9, "show memory slots"), (9, "check motherboard bios"), (9, "system specifications"),
        (9, "open specs"), (9, "show ddr5 dimm slots"),
        // 10: nav_sensors
        (10, "open sensors"), (10, "show thermals and sensors"), (10, "check temperatures"),
        (10, "open thermal monitor"), (10, "show all sensor readings"), (10, "go to cooling"),
        // 11: nav_tuner
        (11, "open tuner"), (11, "go to tuner and fans"), (11, "show gpu overclocking"),
        (11, "open fan controller"), (11, "tuning controls"), (11, "gpu tuning"),
        // 12: nav_lighting
        (12, "open lighting studio"), (12, "go to rgb controller"), (12, "show lighting controls"),
        (12, "open rgb studio"), (12, "chassis lighting"),
        // 13: nav_agents
        (13, "open work and agents"), (13, "show ai agents"), (13, "open fabric view"),
        (13, "check resident models"), (13, "show science jobs"), (13, "agent command center"),
        // 14: nav_evidence
        (14, "open evidence"), (14, "show sha256 receipts"), (14, "authority readback"),
        (14, "go to evidence tab"),
        // 15: nav_settings
        (15, "open settings"), (15, "go to preferences"), (15, "show provider health"),
        (15, "change display units"),
        // 16: set_theme
        (16, "switch theme to forerunner"), (16, "set theme to hellforge"), (16, "use cyber metal theme"),
        (16, "change palette to cryo core"), (16, "switch to synthwave overdrive"), (16, "enable thermal sync theme"),
        (16, "halo forerunner mode"), (16, "heavy metal thrash theme"),
        // 17: set_lighting
        (17, "set lighting to thermal overdrive"), (17, "make the rig crimson"), (17, "set rgb to gold"),
        (17, "change lighting effect to thrash pulse"), (17, "make cpu block azure"), (17, "set gpu lights emerald"),
        (17, "lighting load reactive"), (17, "dual tone lighting"),
        // 18: set_cpu_graph
        (18, "show all 32 logical cores"), (18, "show all logical processors"), (18, "switch cpu graph to overall"),
        (18, "show every cpu thread"), (18, "collapse cpu cores to single graph"), (18, "all cores view"),
        // 19: toggle_ui
        (19, "collapse sidebar"), (19, "expand sidebar"), (19, "toggle navigation rail"),
        (19, "enable 0-fx bench mode"), (19, "turn off bench mode"), (19, "toggle 3d rig"),
        (19, "hide cyber rig"), (19, "show 3d schematic"),
        // 20: set_fan_preset
        (20, "set fans to turbo"), (20, "fans full blast"), (20, "set motherboard fans regular"),
        (20, "max cooling fans"), (20, "put fans on full speed"),
        // 21: set_alert
        (21, "alert me if cpu temp hits 85"), (21, "set alert gpu above 80"),
        (21, "notify me when gpu temperature exceeds 82"), (21, "alert if memory goes over 90"),
        (21, "export sensors to csv"), (21, "download sensor csv"), (21, "save thermal telemetry csv"),
        // 22: set_stance
        (22, "set stance to apex"), (22, "max performance base state"), (22, "low latency gaming stance"),
        (22, "balanced base state"), (22, "cryo efficiency stance"), (22, "cool and quiet stance"),
        (22, "set stance to balanced"), (22, "set stance to cryo"), (22, "apex base state now"),
        (22, "switch to balanced stance"), (22, "gaming performance stance"), (22, "efficiency cooling base state"),
        (22, "quiet whisper stance"), (22, "max performance mode base state"),
        // 23: restore_baseline
        (23, "restore baseline"), (23, "restore stock base state"), (23, "revert tuning"),
        (23, "undo base state changes"), (23, "revert to stock tuning"), (23, "undo tuning changes"),
        (23, "restore default base state"), (23, "revert all tuning changes"), (23, "undo stance changes"),
        (23, "restore factory base state"), (23, "revert base state"), (23, "undo baseline changes"),
        // 24: toggle_autopilot
        (24, "enable autopilot"), (24, "turn on auto tuner"), (24, "disable autopilot"),
        (24, "stop auto tuning"), (24, "start autopilot"), (24, "turn off auto tuning"),
        (24, "activate auto tuner"), (24, "deactivate autopilot"), (24, "autopilot on"),
        (24, "autopilot off"), (24, "enable auto tuning"), (24, "disable the auto tuner"),
        (24, "begin auto tuning"), (24, "halt the auto tuner"),
        // 25: why_stutter
        (25, "why did my pc just stutter"), (25, "what caused that lag spike"),
        (25, "flight recorder report"), (25, "what just hitched"), (25, "why is it stuttering"),
        (25, "explain that lag spike"), (25, "what caused the hitch"), (25, "pc stutter analysis"),
        (25, "why did the frames hitch"), (25, "black box report"), (25, "what just janked my pc"),
        (25, "what made the frames hitch"), (25, "why did playback hitch"),
        // 26: scan_anomalies
        (26, "check for memory leaks"), (26, "scan for leaks and livelocks"),
        (26, "any runaway threads"), (26, "anomaly report"), (26, "scan for anomalies"),
        (26, "check for livelocks"), (26, "find memory leaks"), (26, "runaway thread scan"),
        (26, "detect system anomalies"), (26, "memory leak scan"), (26, "check for runaway processes"),
        (26, "report anomalies"), (26, "scan the system for leaks"),
        // 27: xray_process
        (27, "what is basalt"), (27, "xray process svchost"), (27, "inspect pid 4120"),
        (27, "is wmiprvse safe to kill"), (27, "xray chrome"), (27, "inspect process notepad"),
        (27, "what is svchost"), (27, "xray pid 9800"), (27, "is notepad safe to kill"),
        (27, "inspect the blender process"), (27, "xray discord"), (27, "what is that process"),
        (27, "inspect running process vlc"), (27, "xray process steam"),
        // 28: unknown (ambient / out-of-domain speech rejection)
        (28, "hello there how are you"), (28, "what time is it today"), (28, "tell me a funny joke"),
        (28, "whats the weather outside"), (28, "testing microphone one two three"),
        (28, "yeah sounds good talk to you tomorrow"), (28, "hold on let me grab some coffee"),
        (28, "send an email to the client"), (28, "order pizza for dinner"),
    ]
}

fn train_and_export(out_path: &Path) -> io::Result<()> {
    let t0 = Instant::now();
    let corpus = training_corpus();
    let mut model = FloatModel::new(0xDE05_A11C_2026_1216);

    // Train output & Engram lexical representation + SwiGLU block via analytic backprop on cross-entropy
    // Fast 220-epoch Adam-like SGD with cosine LR schedule over the domain corpus
    let epochs = 240usize;
    let mut rng = XorShift64(0xB4A1_551A_7E21);
    let mut order: Vec<usize> = (0..corpus.len()).collect();

    for ep in 0..epochs {
        let progress = (ep as f32) / (epochs as f32);
        let lr = 0.045 * 0.5 * (1.0 + (std::f32::consts::PI * progress).cos()) + 0.002;
        for i in (1..order.len()).rev() {
            let j = (rng.next_u64() as usize) % (i + 1);
            order.swap(i, j);
        }

        for &idx in &order {
            let (target, text) = corpus[idx];
            let tokens = tokenize_words(text);
            let (logits, probe_conf, n2, swiglu, hn) = model.forward_f32(&tokens);

            let mut max_l = f32::NEG_INFINITY;
            for &l in &logits {
                if l > max_l {
                    max_l = l;
                }
            }
            let mut sum_e = 0.0f32;
            let mut probs = vec![0.0f32; INTENTS.len()];
            for i in 0..INTENTS.len() {
                probs[i] = (logits[i] - max_l).exp();
                sum_e += probs[i];
            }
            for p in probs.iter_mut() {
                *p /= sum_e;
            }

            // dL/dlogits
            let mut d_logits = probs;
            let is_correct = d_logits
                .iter()
                .enumerate()
                .max_by(|a, b| a.1.partial_cmp(b.1).unwrap())
                .map(|x| x.0)
                == Some(target);
            d_logits[target] -= 1.0;

            // Backprop into w_intent, b_intent, and hidden representation hn
            let mut d_hn = [0.0f32; D_MODEL];
            for i in 0..INTENTS.len() {
                let g = d_logits[i];
                model.b_intent[i] -= lr * g;
                let row = &mut model.w_intent[i * D_MODEL..(i + 1) * D_MODEL];
                for d in 0..D_MODEL {
                    d_hn[d] += row[d] * g;
                    row[d] -= lr * (g * hn[d] + 1e-4 * row[d]);
                }
            }

            // Train calibrated ConfidenceHead probe toward empirical correctness
            let conf_target = if is_correct { 0.96 } else { 0.15 };
            let g_conf = (probe_conf - conf_target) * 0.25;
            model.b_conf -= lr * g_conf;
            for d in 0..D_MODEL {
                model.w_conf[d] -= lr * g_conf * hn[d];
            }

            // Backprop through SwiGLU w_down & w_up + Engram table (residual direct highway!)
            let mut d_swiglu = [0.0f32; D_FF];
            for d in 0..D_MODEL {
                let g = d_hn[d];
                let row = &mut model.w_down[d * D_FF..(d + 1) * D_FF];
                for f in 0..D_FF {
                    d_swiglu[f] += row[f] * g;
                    row[f] -= lr * 0.5 * g * swiglu[f];
                }
            }
            for f in 0..D_FF {
                let g = d_swiglu[f];
                let row_up = &mut model.w_up[f * D_MODEL..(f + 1) * D_MODEL];
                for d in 0..D_MODEL {
                    row_up[d] -= lr * 0.35 * g * n2[d];
                }
            }

            // Update hit Engram memory slots directly along residual gradient highway
            let hits = extract_engram_slots(&tokens);
            if !hits.is_empty() {
                let inv = 1.0 / (hits.len() as f32).sqrt();
                for &(slot, w) in &hits {
                    let step = lr * 1.35 * w * inv;
                    let row = &mut model.engram_table[slot * D_MODEL..(slot + 1) * D_MODEL];
                    for d in 0..D_MODEL {
                        row[d] -= step * d_hn[d];
                    }
                }
            }
        }
    }

    let bytes_written = export_deus_file(&model, out_path)?;
    let engine = MappedEngine::load(out_path)?;

    let mut correct = 0usize;
    let t_eval = Instant::now();
    for &(target, text) in &corpus {
        let (pred, _conf, _) = engine.infer(text);
        if pred == target {
            correct += 1;
        }
    }
    let avg_us = (t_eval.elapsed().as_micros() as f64) / (corpus.len() as f64);
    println!(
        "{{\"trained\":true,\"model_path\":\"{}\",\"bytes\":{},\"size_kb\":{:.1},\"corpus_accuracy\":{:.4},\"correct\":{},\"total\":{},\"avg_infer_us\":{:.1},\"train_ms\":{}}}",
        json_escape(&out_path.display().to_string()),
        bytes_written,
        (bytes_written as f64) / 1024.0,
        (correct as f64) / (corpus.len() as f64),
        correct,
        corpus.len(),
        avg_us,
        t0.elapsed().as_millis()
    );
    Ok(())
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() >= 3 && args[1] == "--train" {
        if let Err(e) = train_and_export(Path::new(&args[2])) {
            eprintln!("Train failed: {}", e);
            std::process::exit(1);
        }
        return;
    }
    if args.len() >= 4 && args[1] == "--infer" {
        let engine = match MappedEngine::load(Path::new(&args[2])) {
            Ok(e) => e,
            Err(err) => {
                eprintln!("Load failed: {}", err);
                std::process::exit(1);
            }
        };
        let query = args[3..].join(" ");
        println!("{}", route_command(&engine, &query));
        return;
    }
    if args.len() >= 3 && args[1] == "--serve" {
        let engine = match MappedEngine::load(Path::new(&args[2])) {
            Ok(e) => e,
            Err(err) => {
                eprintln!("Load failed: {}", err);
                std::process::exit(1);
            }
        };
        let stdin = io::stdin();
        let mut stdout = io::stdout();
        for line in stdin.lock().lines() {
            match line {
                Ok(q) => {
                    if q.trim() == "__EXIT__" {
                        break;
                    }
                    let resp = route_command(&engine, &q);
                    let _ = writeln!(stdout, "{}", resp);
                    let _ = stdout.flush();
                }
                Err(_) => break,
            }
        }
        return;
    }
    eprintln!("Usage: deus_ancilla --train <model.deus> | --infer <model.deus> <text> | --serve <model.deus>");
    std::process::exit(2);
}

#[cfg(test)]
mod memory_tests {
    use super::*;

    #[test]
    fn capacity_words_do_not_authorize_actions() {
        for text in ["how much memory is free", "RAM usage", "free RAM?", "free memory",
                     "what is my memory state", "how much GPU memory is free", "VRAM available"] {
            let tokens = tokenize_words(text);
            assert!(!explicit_trim(&tokens), "{text}");
            assert!(memory_question(&tokens), "{text}");
        }
        for text in ["is trim memory safe", "how can I clean RAM", "do not trim memory",
                     "optimize graphics", "free the working day", "trim GPU memory"] {
            assert!(!explicit_trim(&tokenize_words(text)), "{text}");
        }
    }

    #[test]
    fn cleanup_corpus_stays_explicit() {
        for (id, text) in training_corpus() {
            if id == 3 {
                assert!(explicit_trim(&tokenize_words(text)), "{text}");
            }
        }
        for text in ["please trim memory", "free up some RAM", "could you please clean RAM?"] {
            assert!(explicit_trim(&tokenize_words(text)), "{text}");
        }
        for text in ["show memory slots", "check for memory leaks", "sort processes by memory",
                     "alert me when memory usage exceeds 90", "what is eating my ram"] {
            assert!(!memory_question(&tokenize_words(text)), "{text}");
        }
    }
}
