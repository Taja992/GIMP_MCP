"""Reading graphics memory (gimp_viewer/gpu.py) on every kind of computer, with fake readings."""

from collections.abc import Sequence
from pathlib import Path

from gimp_viewer.gpu import (
    MIB,
    GpuMemory,
    from_amd_files,
    from_mac,
    from_nvidia_smi,
    from_windows_counters,
    read_gpu_memory,
    run_command,
)

GIB = 1024**3
TYPEPERF_OUTPUT = """\

"(PDH-CSV 4.0)","\\\\PC\\GPU Adapter Memory(luid_a_phys_0)\\Dedicated Usage","\\\\PC\\GPU Adapter Memory(luid_b_phys_0)\\Dedicated Usage"
"12/04/2026 16:24:21.088","10000000000.000000","0.000000"
Exiting, please wait...
The command completed successfully.
"""
VM_STAT_OUTPUT = """\
Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                               100000.
Pages active:                             500000.
Pages inactive:                           50000.
Pages speculative:                        10000.
"""


def answers(outputs: dict[str, str]):
    """A fake command runner: the output for a command's program name, or None (missing)."""

    def run(command: Sequence[str]) -> str | None:
        return outputs.get(command[0])

    return run


def amd_card(folder: Path, name: str, used: int, total: int) -> None:
    device = folder / name / "device"
    device.mkdir(parents=True)
    (device / "mem_info_vram_used").write_text(f"{used}\n")
    (device / "mem_info_vram_total").write_text(f"{total}\n")


def test_nvidia_smi_gives_the_biggest_card_in_mib():
    run = answers({"nvidia-smi": "1024, 4096\n9349, 16303\n"})

    assert from_nvidia_smi(run) == GpuMemory(9349 * MIB, 16303 * MIB)


def test_no_nvidia_smi_means_no_reading():
    assert from_nvidia_smi(answers({})) is None
    assert from_nvidia_smi(answers({"nvidia-smi": "[N/A], [N/A]\n"})) is None


def test_amd_cards_on_linux_are_read_from_the_drivers_files(tmp_path: Path):
    amd_card(tmp_path, "card0", used=1 * GIB, total=2 * GIB)  # a small built-in one
    amd_card(tmp_path, "card1", used=3 * GIB, total=16 * GIB)
    (tmp_path / "card2" / "device").mkdir(parents=True)  # another brand: no such files

    assert from_amd_files(tmp_path) == GpuMemory(3 * GIB, 16 * GIB)


def test_windows_counters_work_for_any_brand():
    card = from_windows_counters(
        answers({"typeperf": TYPEPERF_OUTPUT}), lambda: [2 * GIB, 16 * GIB]
    )

    assert card == GpuMemory(10_000_000_000, 16 * GIB)


def test_windows_without_counters_or_sizes_has_no_reading():
    assert from_windows_counters(answers({}), lambda: [16 * GIB]) is None
    assert from_windows_counters(answers({"typeperf": TYPEPERF_OUTPUT}), lambda: []) is None


def test_a_mac_shows_the_memory_its_gpu_shares():
    run = answers({"sysctl": f"{32 * GIB}\n", "vm_stat": VM_STAT_OUTPUT})

    card = from_mac(run)

    free = (100000 + 50000 + 10000) * 16384
    assert card == GpuMemory(32 * GIB - free, 32 * GIB, shared=True)


def test_each_system_uses_its_own_reader(tmp_path: Path):
    amd_card(tmp_path, "card0", used=GIB, total=8 * GIB)
    windows = answers({"typeperf": TYPEPERF_OUTPUT})

    assert read_gpu_memory(system="Linux", run=answers({}), drm_folder=tmp_path) == GpuMemory(
        GIB, 8 * GIB
    )
    assert read_gpu_memory(system="Windows", run=windows, card_sizes=lambda: [16 * GIB]) == (
        GpuMemory(10_000_000_000, 16 * GIB)
    )
    nvidia = answers({"nvidia-smi": "100, 200\n", "typeperf": TYPEPERF_OUTPUT})
    assert read_gpu_memory(system="Windows", run=nvidia, card_sizes=lambda: [GIB]) == GpuMemory(
        100 * MIB, 200 * MIB
    )  # NVIDIA's own tool first, on any system


def test_an_unknown_system_has_no_reading():
    assert read_gpu_memory(system="Plan9", run=answers({})) is None


def test_free_memory_never_goes_below_zero():
    assert GpuMemory(10, 8).free == 0


def test_a_missing_command_is_no_answer():
    assert run_command(["no-such-program-gimp-mcp"]) is None
