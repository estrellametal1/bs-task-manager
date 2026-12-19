# BS Task Manager 0.13.0 candidate

## Hardware control

Both Windows formats use the same code for Ancilla, NVIDIA GPU controls, ASUS presets and the CPU and memory review. The frozen app can run the controller and CUDA trial worker without a separate Python or PyTorch installation. No personal profiles or vendor drivers are bundled.

| Capability | Evidence and remaining limits |
| --- | --- |
| Ancilla | Local classifier and memory questions exercised. Simulated voice transcripts cover questions, negation and explicit fan commands. A physical microphone test is pending. |
| NVIDIA | One Windows RTX 4090 host. Two GPU fan readbacks, power and clock ranges, competing controller detection and packaged broker startup. Device selection beyond one adapter tested with fixtures. |
| CUDA worker | Short FP16, FP32 and FP64 correctness checks on hardware. Full thermal sweeps, gains, sustained stability and physical clock, fan and power changes remain unverified. |
| ASUS Fan Xpert | Signed helper discovery and stored curve readback. Preset dispatch and failure paths tested with fixtures. Physical preset change and RPM verification pending. |
| CPU and memory | Windows policy controls and local hardware comparison. No direct CPU multiplier, CPU or DDR voltage, memory timing or firmware writes. A real memory change across reboot is pending. |
| Additional devices | No AMD or Intel GPU writes, generic motherboard fan writes or custom curve editor. A sensor alone does not establish write support. |
| Packaging | Unsigned candidate. Test the ZIP and installer separately. Clean second-host, standard-user Windows consent and post-crash recovery remain open. |

## Checks before distribution

Run the unit suite, offline browser checks and package verifier in the README. Verify the SHA-256 values against the exact release manifest. Exercise the real controls and rollback on a stable, supported host with other hardware controllers closed. Keep v0.12.4 for rollback. No user setting changes are required to run the automated checks.

[User guide](ANCILLA_AND_TUNER_GUIDE.md) · [NVIDIA device controls](https://docs.nvidia.com/deploy/nvml-api/group__nvmlDeviceCommands.html)
