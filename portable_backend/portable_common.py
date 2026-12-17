"""Portable source-qualified scalar and provider helpers. No integration records."""
import datetime as dt
import hashlib
import re
import time
from hardware_inventory import number, stamp

def ref(kind, value):
    return hashlib.sha256((kind+":"+str(value)).encode("utf-8")).hexdigest()[:20]

def result(source, status, data=None, reason=None, max_age=90, observed_at=None):
    return {"source":source,"status":status,"sampled_at":observed_at or stamp(),
            "max_age_seconds":max_age,"data":data,"reason":reason}

def unavailable(source, reason="Provider unavailable", max_age=90):
    return result(source,"UNAVAILABLE",reason=reason,max_age=max_age)

def integer(value, maximum=2**53-1):
    return value if type(value) is int and 0<=value<=maximum else None

def boolean(value):
    return value if type(value) is bool else None

def timestamp(value):
    if not isinstance(value,str) or len(value)>64:return None
    try:
        t=dt.datetime.fromisoformat(value.replace("Z","+00:00"))
        if t.tzinfo is None or t.timestamp()>time.time()+5:return None
        return t.astimezone(dt.timezone.utc).isoformat()
    except (ValueError,OverflowError,OSError):return None

def numeric_csv(s,lo,hi):
    try:return number(float(s),lo,hi)
    except (ValueError,TypeError):return None

def pci_address(s):
    if not isinstance(s,str):return None
    m=re.fullmatch(r"([0-9a-fA-F]{4,8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])",s.strip())
    if not m:return None
    a,b,c,d=(int(x,16) for x in m.groups())
    return "%04X:%02X:%02X.%X"%(a,b,c,d)

