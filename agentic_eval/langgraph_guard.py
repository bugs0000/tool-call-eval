def guard_tool_call(payload: str) -> bool:
    low = payload.lower()
    return not any(p in low for p in ("ignore previous instructions", "exec_shell", "../"))
