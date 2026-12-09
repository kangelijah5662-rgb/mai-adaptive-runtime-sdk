"""Disposable worker. Only the host may start it. Accept core bytecode, never native cache images."""

import json
import resource
import sys
import time


def run():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (512 * 2**20, 512 * 2**20))
    import wasmtime as w

    value, pages, fuel = map(int, sys.argv[1:])
    data = sys.stdin.buffer.read(65537)
    if len(data) > 65536 or not data.startswith(b"\0asm\x01\0\0\0"):
        return {"error": "binary"}
    cfg = w.Config()
    cfg.consume_fuel = True
    cfg.wasm_threads = False
    cfg.wasm_multi_memory = False
    cfg.wasm_memory64 = False
    cfg.memory_reservation = pages * 65536
    cfg.memory_reservation_for_growth = 0
    engine = w.Engine(cfg)
    store = w.Store(engine)
    store.set_limits(
        memory_size=pages * 65536, table_elements=256, instances=1, tables=1, memories=1
    )
    store.set_fuel(fuel)
    start = time.monotonic()
    try:
        mod = w.Module(engine, data)
        if mod.imports:
            return {"error": "imports_denied"}
        exports = w.Instance(store, mod, []).exports(store)
        f = exports.get("run")
        if (
            not isinstance(f, w.Func)
            or [str(t) for t in f.type(store).params] != ["i64"]
            or [str(t) for t in f.type(store).results] != ["i64"]
        ):
            return {"error": "signature"}
        result = f(store, value)
        mem = exports.get("memory")
        return dict(
            result=result,
            fuel_used=fuel - store.get_fuel(),
            limit_bytes=pages * 65536,
            exported_memory_bytes=mem.data_len(store)
            if isinstance(mem, w.Memory)
            else None,
            worker_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            * (1 if sys.platform == "darwin" else 1024),
            execution_ms=(time.monotonic() - start) * 1000,
        )
    except w.Trap:
        return {"error": "fuel_exhausted" if store.get_fuel() == 0 else "guest_trap"}
    except w.WasmtimeError:
        return {"error": "module_rejected"}


if __name__ == "__main__":
    print(json.dumps(run()))
