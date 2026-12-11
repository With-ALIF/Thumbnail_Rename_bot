import os
import time

from bot.config import BOT_START_TIME
from bot.stats import get_or_init_start_time


def format_uptime(start_time: float | None = None) -> str:
    effective_start = get_or_init_start_time(BOT_START_TIME) if start_time is None else start_time
    elapsed = max(0, int(time.time() - effective_start))
    days, rem = divmod(elapsed, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{days}d {hours}h {minutes}m {seconds}s"


def get_system_metrics() -> dict[str, str]:
    uptime = format_uptime()
    try:
        import psutil

        cpu_pct = psutil.cpu_percent(interval=0.2)
        mem = psutil.virtual_memory()
        proc_mb = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
        used_mb = mem.used / (1024 * 1024)
        total_mb = mem.total / (1024 * 1024)
        return {
            "uptime": uptime,
            "cpu": f"{cpu_pct:.1f}%",
            "ram": f"{used_mb:.0f} MB / {total_mb:.0f} MB ({mem.percent:.1f}%)",
            "bot_ram": f"{proc_mb:.1f} MB",
        }
    except Exception:
        cpu_str = "N/A"
        ram_str = "N/A"
        try:
            if hasattr(os, "getloadavg"):
                cpu_str = f"Load {os.getloadavg()[0]:.2f}"
            if os.path.exists("/proc/meminfo"):
                info: dict[str, int] = {}
                with open("/proc/meminfo", "r", encoding="utf-8") as f:
                    for line in f:
                        parts = line.split()
                        if len(parts) >= 2 and parts[1].isdigit():
                            info[parts[0].rstrip(":")] = int(parts[1])
                total_kb = info.get("MemTotal", 0)
                avail_kb = info.get("MemAvailable", 0)
                if total_kb > 0:
                    used_mb = (total_kb - avail_kb) / 1024
                    total_mb = total_kb / 1024
                    pct = (total_kb - avail_kb) * 100 / total_kb
                    ram_str = f"{used_mb:.0f} MB / {total_mb:.0f} MB ({pct:.1f}%)"
        except OSError:
            pass
        return {
            "uptime": uptime,
            "cpu": cpu_str,
            "ram": ram_str,
            "bot_ram": "N/A",
        }
