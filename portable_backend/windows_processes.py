"""Bulk read-only Windows process inventory plus documented GetProcessTimes.

Only documented SYSTEM_PROCESS_INFORMATION fields are decoded. Reserved bytes
are not reinterpreted as CPU/RNG/time data. No access/priority/affinity writes.
Microsoft warns this query ABI can change; structural checks fail closed.
"""
import ctypes as c
import os


class UnicodeString(c.Structure):
    _fields_=[("length",c.c_uint16),("maximum",c.c_uint16),("buffer",c.c_void_p)]


class ProcessPrefix(c.Structure):
    _fields_=[("next",c.c_uint32),("threads",c.c_uint32),("reserved1",c.c_byte*48),
              ("image",UnicodeString),("priority",c.c_int32),("pid",c.c_void_p),("parent",c.c_void_p),
              ("handles",c.c_uint32),("session",c.c_uint32),("reserved3",c.c_void_p),
              ("peak_virtual",c.c_size_t),("virtual",c.c_size_t),("reserved4",c.c_uint32),
              ("peak_working",c.c_size_t),("working",c.c_size_t)]


class FileTime(c.Structure):
    _fields_=[("low",c.c_uint32),("high",c.c_uint32)]
    def seconds(self):return ((self.high<<32)|self.low)/10_000_000


def decode(buffer, length):
    base=c.addressof(buffer);offset=0;rows=[];size=c.sizeof(ProcessPrefix)
    while True:
        if offset+size>length or len(rows)>20000:
            raise ValueError("Invalid Windows process record bounds")
        record=ProcessPrefix.from_buffer(buffer,offset)
        pid=int(record.pid or 0)
        image=record.image;name="System Idle Process" if pid==0 else "System" if pid==4 else f"PID {pid}"
        if image.length:
            pointer=image.buffer or 0
            if image.length>4096 or image.length%2 or not base<=pointer<=base+length-image.length:
                raise ValueError("Invalid Windows process name pointer")
            name=c.string_at(pointer,image.length).decode("utf-16-le")
        rows.append({"pid":pid,"name":name,"threads":record.threads,"ram_bytes":record.working,
                     "handles":record.handles,"session_id":record.session})
        if not record.next:break
        if record.next<size or record.next%8 or offset+record.next>=length:
            raise ValueError("Invalid Windows process chain")
        offset+=record.next
    return rows


def process_snapshot():
    if os.name!="nt" or c.sizeof(c.c_void_p)!=8:
        raise OSError("Bulk process reader requires Windows x64")
    ntdll=c.WinDLL("ntdll")
    query=ntdll.NtQuerySystemInformation
    query.argtypes=[c.c_uint32,c.c_void_p,c.c_uint32,c.POINTER(c.c_uint32)];query.restype=c.c_int32
    requested=1024*1024
    for _ in range(5):
        buffer=c.create_string_buffer(requested);length=c.c_uint32()
        code=query(5,buffer,requested,c.byref(length))
        if code==0:
            if not c.sizeof(ProcessPrefix)<=length.value<=requested:raise OSError("Invalid Windows process result length")
            rows=decode(buffer,length.value);break
        if code & 0xffffffff != 0xc0000004:raise OSError(f"NtQuerySystemInformation returned 0x{code&0xffffffff:08x}")
        requested=max(requested*2,length.value+65536)
        if requested>64*1024*1024:raise OSError("Windows process inventory exceeded 64 MiB budget")
    else:raise OSError("Windows process list changed repeatedly; no sample invented")
    kernel=c.WinDLL("kernel32",use_last_error=True)
    kernel.OpenProcess.argtypes=[c.c_uint32,c.c_bool,c.c_uint32];kernel.OpenProcess.restype=c.c_void_p
    kernel.GetProcessTimes.argtypes=[c.c_void_p,*([c.POINTER(FileTime)]*4)];kernel.GetProcessTimes.restype=c.c_bool
    kernel.CloseHandle.argtypes=[c.c_void_p];kernel.CloseHandle.restype=c.c_bool
    for row in rows:
        row.update(created=None,user_seconds=None,kernel_seconds=None,status="Observed",user=None)
        handle=kernel.OpenProcess(0x1000,False,row["pid"])
        if not handle:
            row["status"]="Timing access unavailable";continue
        try:
            created,exited,kt,ut=FileTime(),FileTime(),FileTime(),FileTime()
            if kernel.GetProcessTimes(handle,c.byref(created),c.byref(exited),c.byref(kt),c.byref(ut)):
                row.update(created=created.seconds()-11644473600,user_seconds=ut.seconds(),kernel_seconds=kt.seconds())
            else:row["status"]="Timing access unavailable"
        finally:kernel.CloseHandle(handle)
    return rows
