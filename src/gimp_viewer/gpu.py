"""How much graphics memory is in use and how much there is: any card brand, any system.

The only file that reads GPU memory. Readers are tried in order; the first that gets
an answer wins, none means "unknown" (the page then just leaves the line out):
- nvidia-smi: NVIDIA cards on Windows and Linux (ships with the driver).
- Linux AMD: the amdgpu driver's own files, /sys/class/drm/card*/device/mem_info_vram_*.
- Windows, any brand: the "GPU Adapter Memory" counters Task Manager shows (typeperf),
  with each card's size from the registry.
- Mac: Apple chips share the normal memory with the GPU, so that memory is shown.

Close, not exact: with two cards, the biggest one is shown. Outside commands get a
short timeout, and a missing command just means "try the next reader".
"""

import csv
import platform
import re
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

COMMAND_TIMEOUT = 5  # seconds; typeperf takes about one (it samples for a second)
MIB = 1024**2
DRM_FOLDER = Path("/sys/class/drm")  # Linux: one folder per graphics card
WINDOWS_COUNTER = r"\GPU Adapter Memory(*)\Dedicated Usage"
WINDOWS_ADAPTERS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
WINDOWS_SIZE_VALUE = "HardwareInformation.qwMemorySize"

RunCommand = Callable[[Sequence[str]], str | None]  # a command's output, or None if it failed


@dataclass(frozen=True)
class GpuMemory:
    """Graphics memory in bytes, and what it is ("GPU", or memory the GPU shares)."""

    used: int
    total: int
    shared: bool = False  # True: no memory of its own (Apple chips), the computer's memory

    @property
    def free(self) -> int:
        """What's left."""
        return max(0, self.total - self.used)


def run_command(command: Sequence[str]) -> str | None:
    """Run a command and return what it printed; None if it's missing, fails or hangs."""
    try:
        done = subprocess.run(
            command, capture_output=True, text=True, timeout=COMMAND_TIMEOUT, check=True
        )
    except (OSError, subprocess.SubprocessError):  # not installed, an error, too slow
        return None
    return done.stdout


def from_nvidia_smi(run: RunCommand) -> GpuMemory | None:
    """NVIDIA: `nvidia-smi` prints "used, total" in MiB, one line per card."""
    output = run(
        ["nvidia-smi", "--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"]
    )
    cards = []
    for line in (output or "").splitlines():
        try:
            used, total = (int(part) * MIB for part in line.split(","))
        except ValueError:
            continue  # a line that isn't two numbers
        cards.append(GpuMemory(used, total))
    return max(cards, key=lambda card: card.total, default=None)


def from_amd_files(folder: Path = DRM_FOLDER) -> GpuMemory | None:
    """Linux AMD: the amdgpu driver writes each card's memory in bytes to two small files."""
    cards = []
    for device in sorted(folder.glob("card*/device")):
        try:
            used = int((device / "mem_info_vram_used").read_text())
            total = int((device / "mem_info_vram_total").read_text())
        except (OSError, ValueError):
            continue  # another brand, or not a card
        cards.append(GpuMemory(used, total))
    return max(cards, key=lambda card: card.total, default=None)


def windows_card_sizes() -> list[int]:
    """Every graphics card's memory size in bytes, from the Windows registry (any brand)."""
    import winreg  # Windows only: imported here so the module loads everywhere

    sizes = []
    try:
        adapters = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WINDOWS_ADAPTERS)
    except OSError:
        return []
    with adapters:
        for index in range(winreg.QueryInfoKey(adapters)[0]):
            try:
                with winreg.OpenKey(adapters, winreg.EnumKey(adapters, index)) as card:
                    size, _ = winreg.QueryValueEx(card, WINDOWS_SIZE_VALUE)
            except OSError:
                continue  # a folder without a size ("Properties", a virtual adapter)
            sizes.append(int.from_bytes(size, "little") if isinstance(size, bytes) else int(size))
    return sizes


def from_windows_counters(
    run: RunCommand, card_sizes: Callable[[], list[int]] = windows_card_sizes
) -> GpuMemory | None:
    """Windows, any brand: the busiest card's memory in use against the biggest card's size."""
    sizes = card_sizes()
    output = run(["typeperf", WINDOWS_COUNTER, "-sc", "1"])
    if not sizes or not output:
        return None
    rows = [row for row in csv.reader(output.splitlines()) if len(row) > 1]
    if len(rows) < 2:  # a header and one sample
        return None
    try:
        used = max(int(float(value)) for value in rows[1][1:])
    except ValueError:
        return None
    return GpuMemory(used, max(sizes))


def from_mac(run: RunCommand) -> GpuMemory | None:
    """Apple chips: the GPU uses the normal memory, so show that (in use = not free)."""
    total = run(["sysctl", "-n", "hw.memsize"])
    stats = run(["vm_stat"])
    if not total or not stats:
        return None
    page = re.search(r"page size of (\d+) bytes", stats)
    free = re.findall(r"Pages (?:free|inactive|speculative):\s+(\d+)", stats)
    if not page or not free:
        return None
    free_bytes = sum(int(count) for count in free) * int(page.group(1))
    return GpuMemory(int(total) - free_bytes, int(total), shared=True)


def read_gpu_memory(
    *,
    system: str | None = None,
    run: RunCommand = run_command,
    drm_folder: Path = DRM_FOLDER,
    card_sizes: Callable[[], list[int]] = windows_card_sizes,
) -> GpuMemory | None:
    """The graphics memory of this computer, from the first reader that answers; None: unknown.

    Args:
        system: platform.system()'s name ("Windows", "Linux", "Darwin"); tests pass one.
        run: Runs an outside command; tests pass a fake.
        drm_folder: Linux's graphics card folder; tests pass a temp folder.
        card_sizes: Reads Windows' card sizes; tests pass a fake.
    """
    system = system or platform.system()
    if card := from_nvidia_smi(run):
        return card
    match system:
        case "Linux":
            return from_amd_files(drm_folder)
        case "Windows":
            return from_windows_counters(run, card_sizes)
        case "Darwin":
            return from_mac(run)
    return None
