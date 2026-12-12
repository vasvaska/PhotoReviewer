"""Temporary Windows read-only handling without changing access-control lists."""
import contextlib,os,stat

@contextlib.contextmanager
def temporarily_writable(path,original_mode=None):
    mode=original_mode if original_mode is not None else path.stat().st_mode if path.exists() else None
    readonly=os.name=='nt' and mode is not None and not bool(mode&stat.S_IWRITE)
    if readonly and path.exists():os.chmod(path,mode|stat.S_IWRITE)
    try:
        yield readonly
    finally:
        if readonly and path.exists():os.chmod(path,mode)
