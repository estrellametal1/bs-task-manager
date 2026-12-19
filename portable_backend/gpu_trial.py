"""Standalone CUDA driver trial for the portable and installed controller.

This measures two synthetic matrix shapes. It makes no claim about model
throughput or game FPS. A known exact result is checked for every output.
"""
import argparse
import ctypes as c
import json
import math
import os
from pathlib import Path
import re
import statistics
import struct
import time
import uuid

FORMATS = {"fp32": "f", "fp64": "d", "ai_fp16": "e"}
WIDTH = 512


def fixture(precision, rows):
    """A has alternating signed half-rows. B changes at the inner midpoint.
    All inputs and intermediate sums are exactly representable in binary.
    """
    fmt = FORMATS[precision]
    output = "d" if fmt == "d" else "f"
    def pack(values, kind=fmt):
        return struct.pack("<" + str(len(values)) + kind, *values)
    a = b""
    ref = b""
    left = [1, -1, .5, -.5]
    right = [.25, .5, -.25, .75]
    for i in range(4):
        x, y = left[i], left[(i+1) % 4]
        a += pack([x]*256 + [y]*256)
        ref += pack([256*(x*right[j]+y*right[(j+1)%4]) for j in range(4)]*128, output)
    b = pack(right*128)*256 + pack((right[1:]+right[:1])*128)*256
    return a*(rows//4), b, ref*(rows//4)


def ptx(precision):
    size = struct.calcsize("<"+FORMATS[precision])
    kind = "f64" if precision == "fp64" else "f32"
    loads = ("ld.global.b16 %h1,[%rd4]; ld.global.b16 %h2,[%rd5]; "
             "cvt.f32.f16 %v1,%h1; cvt.f32.f16 %v2,%h2;" if size == 2 else
             f"ld.global.{kind} %v1,[%rd4]; ld.global.{kind} %v2,[%rd5];")
    return f""".version 7.0
.target sm_70
.address_size 64
.visible .entry product(.param .u64 a, .param .u64 b, .param .u64 out)
{{
.reg .u32 %r<8>;
.reg .u64 %rd<9>;
.reg .b16 %h<3>;
.reg .{kind} %v<4>;
.reg .pred %p;
ld.param.u64 %rd1,[a]; ld.param.u64 %rd2,[b]; ld.param.u64 %rd3,[out];
mov.u32 %r1,%ctaid.x; mov.u32 %r2,%tid.x;
mad.lo.u32 %r3,%r1,128,%r2;
and.b32 %r4,%r3,0xfffffe00; and.b32 %r5,%r3,511;
mul.wide.u32 %rd4,%r4,{size}; add.u64 %rd4,%rd4,%rd1;
mul.wide.u32 %rd5,%r5,{size}; add.u64 %rd5,%rd5,%rd2;
mul.wide.u32 %rd6,%r3,{max(size,4)}; add.u64 %rd6,%rd6,%rd3;
mov.u32 %r6,0; cvt.rn.{kind}.s32 %v3,%r6;
again:
{loads}
fma.rn.{kind} %v3,%v1,%v2,%v3;
add.u64 %rd4,%rd4,{size}; add.u64 %rd5,%rd5,{size*WIDTH};
add.u32 %r6,%r6,1; setp.lt.u32 %p,%r6,512;
@%p bra again;
st.global.{kind} [%rd6],%v3;
ret;
}}
""".encode()


def measure(precision, quick=False, active=None):
    driver = c.WinDLL(str(Path(os.environ["SystemRoot"])/"System32"/"nvcuda.dll"))
    def call(name, *args):
        rc = getattr(driver, "cu"+name)(*args)
        if rc:
            raise RuntimeError(f"CUDA {name} failed ({rc})")
    dev = c.c_int()
    call("Init", 0)
    call("DeviceGet", c.byref(dev), 0)
    uid = c.create_string_buffer(16)
    call("DeviceGetUuid", c.byref(uid), dev)
    identity = "GPU-"+str(uuid.UUID(bytes=uid.raw))
    if not quick and identity.lower() != os.environ.get("CUDA_VISIBLE_DEVICES", "").lower():
        raise ValueError("Trial device differs from selected GPU")
    context, module, kernel = c.c_void_p(), c.c_void_p(), c.c_void_p()
    call("DevicePrimaryCtxRetain", c.byref(context), dev)
    # The trial always runs in its own process. Release resources on success
    # and on errors, including early compiler or allocation failures.
    buffers = []
    try:
        call("CtxSetCurrent", context)
        call("ModuleLoadData", c.byref(module), c.c_char_p(ptx(precision)))
        call("ModuleGetFunction", c.byref(kernel), module, b"product")
        rows = 16 if quick else 512
        a, b, ref = fixture(precision, rows)
        for data in (a, b, bytes(len(ref))):
            ptr = c.c_uint64()
            call("MemAlloc_v2", c.byref(ptr), c.c_size_t(len(data)))
            buffers.append(ptr)
            call("MemcpyHtoD_v2", ptr, c.c_char_p(data), c.c_size_t(len(data)))
        argv = (c.c_void_p*3)(*(c.addressof(ptr) for ptr in buffers))
        shapes = [(rows, ref), (8, ref[:len(ref)*8//rows])]
        def run(n, expected):
            target = c.create_string_buffer(len(expected))
            call("MemsetD8_v2", buffers[2], 255, c.c_size_t(len(expected)))
            call("CtxSynchronize")
            start = time.perf_counter()
            call("LaunchKernel", kernel, n*WIDTH//128, 1, 1, 128, 1, 1, 0, None, argv, None)
            call("CtxSynchronize")
            seconds = time.perf_counter()-start
            call("MemcpyDtoH_v2", target, buffers[2], c.c_size_t(len(expected)))
            if target.raw != expected:
                raise ArithmeticError("Incorrect CUDA matrix output")
            return seconds
        for shape in shapes:
            run(*shape)
        if active:
            active.touch()
        started = time.monotonic()
        duration = 14.2 if precision == "ai_fp16" else 3.0
        samples = []
        while True:
            samples.append(tuple(run(*shape) for shape in shapes))
            elapsed = time.monotonic()-started
            if quick or elapsed >= duration:
                break
        result = dict(precision=precision, correct=True, workload="CUDA synthetic matrix pair",
                      iterations=len(samples), elapsed_seconds=elapsed, relative_error=0.0,
                      tolerance=1e-7, kernel_seconds_median=statistics.median(map(sum, samples)))
        for phase, times in zip(("prefill", "decode"), zip(*samples)):
            result[phase+"_seconds_median"] = statistics.median(times)
            result[phase+"_seconds_p90"] = sorted(times)[math.ceil(.90*len(times))-1]
        return result
    finally:
        for ptr in buffers:
            driver.cuMemFree_v2(ptr)
        if module:
            driver.cuModuleUnload(module)
        driver.cuDevicePrimaryCtxRelease(dev)


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--precision", choices=FORMATS, required=True)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.self_test:
        print(json.dumps(measure(args.precision, quick=True)))
        return 0
    output = args.output
    if not output or not re.fullmatch(r"trial_[0-9a-f]{32}_\d+_\d+\.json", output.name):
        parser.error("Invalid trial output")
    active = output.with_suffix(".active")
    try:
        result = measure(args.precision, active=active)
        with output.open("x", encoding="utf-8") as f:
            json.dump(result, f, allow_nan=False)
    finally:
        active.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
