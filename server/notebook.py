"""A Jupyter kernel per notebook session."""

import asyncio
import queue
import re
import time
from pathlib import Path

from jupyter_client import AsyncKernelManager

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

STARTUP = """
import warnings
warnings.filterwarnings("ignore")
%matplotlib inline
%load_ext autoreload
%autoreload 2
import pandas as pd
pd.set_option("display.max_columns", 50)
pd.set_option("display.width", 200)
"""


class Kernel:
    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.km: AsyncKernelManager | None = None
        self.kc = None
        self.lock = asyncio.Lock()
        self.busy = False
        self.generation = 0
        self.complete_lock = asyncio.Lock()

    async def start(self):
        self.km = AsyncKernelManager(kernel_name="python3")
        await self.km.start_kernel(cwd=str(self.cwd))
        self.kc = self.km.client()
        self.kc.start_channels()
        await self.kc.wait_for_ready(timeout=90)
        await self.execute(STARTUP, lambda o: None)

    async def restart(self):
        self.generation += 1
        if self.km:
            await self.km.restart_kernel(now=True)
            await self.kc.wait_for_ready(timeout=90)
            await self.execute(STARTUP, lambda o: None)

    async def interrupt(self):
        if self.km:
            await self.km.interrupt_kernel()

    async def shutdown(self):
        try:
            if self.kc:
                self.kc.stop_channels()
            if self.km:
                await self.km.shutdown_kernel(now=True)
        except Exception:
            pass

    async def complete(self, code: str, cursor_pos: int, timeout: float = 2.0) -> dict | None:
        """Ask the running kernel what can go at cursor_pos. It knows the real objects (df columns, methods).
        None while a cell is running (the kernel answers only after it finishes) or on timeout."""
        if not self.kc or self.busy:
            return None
        async with self.complete_lock:
            msg_id = self.kc.complete(code, cursor_pos)
            end = time.time() + timeout
            while time.time() < end:
                try:
                    msg = await self.kc.get_shell_msg(timeout=max(0.05, end - time.time()))
                except queue.Empty:
                    break
                if msg["parent_header"].get("msg_id") == msg_id:
                    return msg["content"]
        return None

    async def execute(self, code: str, on_output, timeout: float = 600) -> tuple[list[dict], int | None]:
        """Runs code; calls on_output(outputs) whenever outputs change. Returns (outputs, execution_count)."""
        async with self.lock:
            self.busy = True
            try:
                return await self._execute(code, on_output, timeout)
            finally:
                self.busy = False

    async def _execute(self, code, on_output, timeout):
        msg_id = self.kc.execute(code)
        outputs: list[dict] = []
        count = None
        start = time.time()
        interrupted = False
        gen = self.generation
        while True:
            if gen != self.generation:
                outputs.append({"type": "error", "ename": "KernelRestarted", "evalue": "", "text": "Kernel restarted"})
                break
            if time.time() - start > timeout and not interrupted:
                await self.interrupt()
                interrupted = True
            try:
                msg = await self.kc.get_iopub_msg(timeout=1)
            except queue.Empty:
                continue
            if msg["parent_header"].get("msg_id") != msg_id:
                continue
            kind = msg["msg_type"]
            c = msg["content"]
            changed = True
            if kind == "stream":
                text = c.get("text", "")
                if outputs and outputs[-1]["type"] == "stream" and outputs[-1]["name"] == c["name"]:
                    outputs[-1]["text"] = (outputs[-1]["text"] + text)[-20000:]
                else:
                    outputs.append({"type": "stream", "name": c["name"], "text": text})
            elif kind in ("execute_result", "display_data"):
                data = c.get("data", {})
                out = {"type": "data"}
                if "image/png" in data:
                    out["png"] = data["image/png"]
                if "text/html" in data:
                    out["html"] = data["text/html"]
                if "text/plain" in data:
                    out["text"] = data["text/plain"]
                outputs.append(out)
                if kind == "execute_result":
                    count = c.get("execution_count")
            elif kind == "error":
                tb = "\n".join(c.get("traceback", []))
                outputs.append({"type": "error", "ename": c.get("ename"), "evalue": c.get("evalue"), "text": ANSI.sub("", tb)})
            elif kind == "execute_input":
                count = c.get("execution_count")
                changed = False
            elif kind == "status" and c.get("execution_state") == "idle":
                break
            else:
                changed = False
            if changed:
                await on_output(outputs) if asyncio.iscoroutinefunction(on_output) else on_output(outputs)
        return outputs, count


def outputs_as_text(outputs: list[dict], limit: int = 1500) -> str:
    """Plain-text view of cell outputs for the interviewer."""
    parts = []
    for o in outputs:
        if o["type"] == "stream":
            parts.append(o["text"])
        elif o["type"] == "data":
            if "text" in o:
                parts.append(o["text"])
            if "png" in o:
                parts.append("[chart image]")
        elif o["type"] == "error":
            parts.append(f"ERROR {o.get('ename')}: {o.get('evalue')}")
    text = "\n".join(parts).strip()
    if len(text) > limit:
        text = text[: limit // 2] + "\n...[truncated]...\n" + text[-limit // 2 :]
    return text
