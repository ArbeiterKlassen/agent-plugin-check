"""Opt-in Windows Task Scheduler snapshot. Never retrieve or run task actions."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import Counter
from pathlib import Path

_QUERY = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$scheduler=New-Object -ComObject Schedule.Service
$scheduler.Connect()
$items=@($scheduler.GetFolder('\').GetTasks(1) | Where-Object {
  $_.Name -match '^(DSH|DeepSeek[-_ ]?Harness).*(Install|Update|Upgrade|Apply|Restart|Patch|Repair)'
} | Select-Object -First 257 | ForEach-Object {
  $info=$_
  $last=if ($info.LastRunTime -and $info.LastRunTime.Year -gt 2000) {
      $info.LastRunTime.ToUniversalTime().ToString('s')
  } else { '' }
  $state=@('Unknown','Disabled','Queued','Ready','Running')[[int]$info.State]
  [pscustomobject]@{name=$info.Name;state=$state;last=$last;
    scheduled=[bool]($info.NextRunTime -and $info.NextRunTime.Year -gt 2000)}
})
ConvertTo-Json -InputObject $items -Compress
"""


def snapshot():
    if sys.platform != "win32":
        raise ValueError("--dsh-tasks requires Windows")
    exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        proc = subprocess.run(
            [str(exe), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _QUERY],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=25,
            check=True,
        )
        rows = json.loads(proc.stdout.decode("utf-8-sig"))
    except (subprocess.SubprocessError, ValueError, OSError) as exc:
        raise ValueError("could not read Windows scheduled tasks") from exc
    if not isinstance(rows, list) or len(rows) > 256:
        raise ValueError("invalid or oversized maintenance snapshot")
    return rows


def check_tasks(rows, report):
    history: Counter[str] = Counter()
    active = future = 0
    for row in rows:
        if row["last"]:
            history[row["last"]] += 1
        state = row["state"]
        if state == "Disabled":
            continue
        name = row["name"][:120]
        if state != "Ready":
            active += 1
            report(
                "UPDATE.TASK_ACTIVE",
                "error",
                "",
                1,
                f"计划任务 {name} 正在运行、排队或状态不明。先确认没有其他维护进程。",
                name,
            )
        elif row["scheduled"]:
            future += 1
            report(
                "UPDATE.TASK_PENDING",
                "error",
                "",
                1,
                f"计划任务 {name} 仍有下次执行时间。请核对触发器，避免手动运行后再次触发。",
                name,
            )
    signals = {
        "匹配任务": len(rows),
        "运行或待核实": active,
        "仍有触发时间": future,
        "历史同秒启动组数": sum(n > 1 for n in history.values()),
    }
    return dict(files=0, skipped=0, bytes=0, signals=signals, skills=[], version="")
