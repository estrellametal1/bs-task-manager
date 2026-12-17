"""Hardware-only slow cache for the standalone Windows distribution.
Extracted qualified readers; no project, model, broker, peer or scheduled-task discovery.
"""
import csv
import ctypes
import datetime as dt
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import time
import psutil
from portable_subprocess import run_external
from hardware_inventory import bounded_json, clean_text, number, stamp, read_firmware, parse_memory_table
from portable_common import ref, boolean, integer, pci_address
from hardware_details import read_platform, read_gpu_capabilities, PLATFORM_SOURCE, GPU_SOURCE as GPU_CAP_SOURCE
from provider_provenance import read_versions, SOURCE as VERSION_SOURCE
TOPOLOGY_SOURCE = "Windows GetLogicalProcessorInformationEx / processor cores"
CLOCK_SOURCE = "Windows CallNtPowerInformation / ProcessorInformation"
STORAGE_SOURCE = "Windows Storage Get-Disk + Get-StorageReliabilityCounter"
CACHE_SOURCE = "Windows GetLogicalProcessorInformationEx / RelationCache"
MAP_SOURCE = "Windows RSMB / SMBIOS Type 19 and 20"
NVIDIA_SOURCE = "NVIDIA nvidia-smi read-only named fields"
ACPI_SOURCE = "Windows root/wmi MSAcpi_ThermalZoneTemperature"
MAX_ROWS = 128
MAX_CPU = 1024
MAX_RECORDS = 4096
CACHE_TYPES = {0:"Unified",1:"Instruction",2:"Data",3:"Trace"}

def result(source, status, data=None, reason=None, max_age=60):
    return {"source": source, "status": status, "sampled_at": stamp(),
            "data": data, "reason": reason, "max_age_seconds": max_age}

def unavailable(source, reason="Provider unavailable", max_age=60):
    return result(source, "UNAVAILABLE", reason=reason, max_age=max_age)

def num(value, lo=0, hi=2**63-1):
    return number(value, lo, hi)

def parse_topology(raw, pointer_size=8):
    """Parse RelationProcessorCore records; no guessing LP order or CPUID."""
    if pointer_size != 8 or not isinstance(raw, bytes) or not 0 < len(raw) <= 1024*1024:
        raise ValueError("64-bit topology buffer required")
    cores, seen = [], set()
    pos = 0
    while pos < len(raw):
        if pos+32 > len(raw) or len(cores) >= MAX_CPU:
            raise ValueError("Topology header out of bounds")
        relationship, size = struct.unpack_from("<II", raw, pos)
        if relationship != 0 or size < 48 or pos+size > len(raw):
            raise ValueError("Invalid processor core record")
        flags, efficiency = struct.unpack_from("<BB", raw, pos+8)
        count = struct.unpack_from("<H", raw, pos+30)[0]
        if not 1 <= count <= 64 or 32+16*count > size:
            raise ValueError("Invalid processor affinity count")
        logical = []
        groups = set()
        for i in range(count):
            mask, group = struct.unpack_from("<QH", raw, pos+32+16*i)
            if not mask or group in groups:
                raise ValueError("Empty or duplicate group affinity")
            groups.add(group)
            for bit in range(64):
                if mask & (1 << bit):
                    key = (group, bit)
                    if key in seen:
                        raise ValueError("Logical CPU assigned to multiple cores")
                    seen.add(key)
                    logical.append({"group": group, "processor": bit})
        cores.append({"core_id": "core:" + ",".join("%d:%d" % (x["group"], x["processor"]) for x in logical),
                      "efficiency_class": efficiency, "smt_flag": bool(flags & 1),
                      "logical_processors": logical})
        pos += size
    if not cores or len(seen)>MAX_CPU:
        raise ValueError("No valid topology")
    classes = []
    for c in sorted({r["efficiency_class"] for r in cores}, reverse=True):
        subset = [r for r in cores if r["efficiency_class"] == c]
        classes.append({"efficiency_class": c, "physical_cores": len(subset),
                        "logical_processors": sum(len(r["logical_processors"]) for r in subset)})
    return {"physical_cores":len(cores), "logical_processors":len(seen),
            "processor_groups":sorted({g for g,_ in seen}), "classes":classes, "cores":cores,
            "qualification":"Windows class ordering, higher means greater intrinsic performance. Not raw CPUID."}

def read_topology():
    try:
        if os.name!="nt" or ctypes.sizeof(ctypes.c_void_p)!=8:
            return unavailable(TOPOLOGY_SOURCE, "64-bit Windows required", 360)
        k=ctypes.WinDLL("kernel32",use_last_error=True)
        fn=k.GetLogicalProcessorInformationEx
        fn.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint32)]
        fn.restype=ctypes.c_int
        size=ctypes.c_uint32()
        if fn(0,None,ctypes.byref(size)) or ctypes.get_last_error()!=122 or not 0<size.value<=1024*1024:
            raise ValueError("Topology size query failed")
        buf=ctypes.create_string_buffer(size.value)
        if not fn(0,buf,ctypes.byref(size)) or size.value>len(buf):
            raise ValueError("Topology query failed")
        data=parse_topology(buf.raw[:size.value])
        count_fn=k.GetActiveProcessorCount
        count_fn.argtypes=[ctypes.c_ushort];count_fn.restype=ctypes.c_uint32
        if data["logical_processors"]!=count_fn(0xffff):
            raise ValueError("Active processor count mismatch")
        return result(TOPOLOGY_SOURCE,"READY",data,max_age=360)
    except (OSError,ValueError,AttributeError,struct.error):
        return unavailable(TOPOLOGY_SOURCE,"Topology unavailable or inconsistent",360)

def parse_power_info(raw, count):
    if not 0<count<=MAX_CPU or len(raw)!=count*24:
        raise ValueError("Power information length mismatch")
    rows=[];seen=set()
    for processor,maximum,current,limit,max_idle,idle in struct.iter_unpack("<6I",raw):
        if processor>=count or processor in seen:
            raise ValueError("Power information numbering mismatch")
        seen.add(processor)
        rows.append({"processor":processor,"maximum_specified_mhz":num(maximum,1,100000),
                     "reported_current_mhz":num(current,1,100000),
                     "reported_limit_mhz":num(limit,1,100000)})
    return sorted(rows,key=lambda r:r["processor"])

def read_processor_clocks(topology):
    try:
        data=topology.get("data") or {}
        if topology.get("status")!="READY" or data.get("processor_groups")!=[0]:
            return unavailable(CLOCK_SOURCE,"No qualified single-group processor numbering")
        count=data["logical_processors"]
        if not 0<count<=MAX_CPU:raise ValueError("Processor count")
        fn=ctypes.WinDLL("powrprof").CallNtPowerInformation
        fn.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.c_ulong,ctypes.c_void_p,ctypes.c_ulong]
        fn.restype=ctypes.c_long
        buf=ctypes.create_string_buffer(count*24)
        status=fn(11,None,0,buf,len(buf))
        if status!=0:raise OSError("ProcessorInformation failed")
        rows=parse_power_info(buf.raw,count)
        return result(CLOCK_SOURCE,"READY",{"group":0,"processors":rows,
                      "qualification":"OS-reported frequency based on processor throttle; not APERF/MPERF effective clock."},max_age=75)
    except (OSError,ValueError,AttributeError,KeyError,struct.error):
        return unavailable(CLOCK_SOURCE,"Processor clock information unavailable",75)

STORAGE_SCRIPT = r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$rows=@(Get-Disk | Select-Object -First 64 | ForEach-Object {
 $d=$_
 $v=[ordered]@{number=[int]$d.Number;model=$d.FriendlyName;bus=$d.BusType.ToString();health=$d.HealthStatus.ToString();size_bytes=$d.Size;status='UNAVAILABLE'}
 try {
  $r=Get-StorageReliabilityCounter -Disk $d -ErrorAction Stop
  if($null -ne $r -and @($r).Count -eq 1){
   $v.status='READY'
   $v.temperature_c=$r.Temperature
   $v.maximum_reported_temperature_c=$r.TemperatureMax
   $v.wear_percent=$r.Wear
   $v.power_on_hours=$r.PowerOnHours
   $v.read_errors_total=$r.ReadErrorsTotal
   $v.write_errors_total=$r.WriteErrorsTotal
  }
 } catch {}
 [pscustomobject]$v
})
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""
def sanitize_storage(raw):
    if not isinstance(raw,list):raise ValueError("Disk rows not an array")
    rows=[];seen=set()
    for d in raw[:64]:
        if not isinstance(d,dict):continue
        i=num(d.get("number"),0,65535)
        if type(i)!=int or i in seen:raise ValueError("Disk number duplicate or invalid")
        seen.add(i)
        row={"disk_number":i,"key":"PhysicalDrive%d"%i,"model":clean_text(d.get("model")),
             "bus":clean_text(d.get("bus")),"health_reported":clean_text(d.get("health")),
             "size_bytes":num(d.get("size_bytes")),"status":"READY" if d.get("status")=="READY" else "UNAVAILABLE"}
        # Preserve explicitly reported zero wear/error counters, but not a
        # zero temperature sentinel. A driver health label is not a diagnosis.
        for name,lo,hi in (("temperature_c",1,150),("maximum_reported_temperature_c",1,150),
                           ("wear_percent",0,100),("power_on_hours",0,2**63-1),
                           ("read_errors_total",0,2**63-1),("write_errors_total",0,2**63-1)):
            row[name]=num(d.get(name),lo,hi) if row["status"]=="READY" else None
        rows.append(row)
    return rows

def read_storage():
    if os.name!="nt":return unavailable(STORAGE_SOURCE,"Windows Storage required",150)
    try:
        exe=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        rows=sanitize_storage(bounded_json([str(exe),"-NoProfile","-NonInteractive","-Command",STORAGE_SCRIPT],20))
        status="READY" if rows and all(r["status"]=="READY" for r in rows) else "PARTIAL" if rows else "UNAVAILABLE"
        return result(STORAGE_SOURCE,status,{"disks":rows,
                      "qualification":"Storage driver-reported counters; no independent SMART/thermal validation."},max_age=150)
    except Exception:
        return unavailable(STORAGE_SOURCE,"Storage reliability query unavailable or timed out",150)

def parse_cache(raw, topology=None):
    if not isinstance(raw,bytes) or not 0<len(raw)<=1024*1024:raise ValueError("Invalid cache buffer")
    pos=0;records=[];seen={}
    classes={}
    if topology:
        for c in topology.get("cores",[]):
            for lp in c.get("logical_processors",[]):
                classes[(lp["group"],lp["processor"])]=c["efficiency_class"]
    while pos<len(raw):
        if pos+40>len(raw) or len(records)>=MAX_RECORDS:raise ValueError("Cache record bounds")
        relation,size=struct.unpack_from("<II",raw,pos)
        if relation!=2 or size<56 or pos+size>len(raw):raise ValueError("Cache relation size")
        level,ways,line,capacity,kind=struct.unpack_from("<BBHII",raw,pos+8)
        n=struct.unpack_from("<H",raw,pos+38)[0]
        if not 1<=level<=8 or kind not in CACHE_TYPES or not 1<=n<=64 or size!=40+16*n or not line or not capacity or ways==0:
            raise ValueError("Invalid cache relationship")
        affinity=set();groups=set()
        for i in range(n):
            mask,group=struct.unpack_from("<QH",raw,pos+40+16*i)
            if not mask or group in groups:raise ValueError("Invalid cache group")
            groups.add(group)
            affinity.update((group,b) for b in range(64) if mask&(1<<b))
        if classes and not affinity.issubset(classes):raise ValueError("Cache affinity not in CPU topology")
        prior=seen.setdefault((level,kind),set())
        if prior&affinity:raise ValueError("Overlapping same-level cache affinity")
        prior.update(affinity)
        records.append({"level":level,"kind":CACHE_TYPES[kind],"size_bytes":capacity,"line_bytes":line,
                        "associativity":"Fully associative" if ways==255 else ways,
                        "shared_logical_processors":len(affinity),
                        "efficiency_classes":sorted({classes[a] for a in affinity}) if classes else [],
                        "cache_ref":ref("cache",(level,kind,tuple(sorted(affinity))))})
        pos+=size
    if not records:raise ValueError("No cache relationships")
    summary={}
    for r in records:
        key=(r["level"],r["kind"],r["size_bytes"],r["line_bytes"],r["associativity"],
             r["shared_logical_processors"],tuple(r["efficiency_classes"]))
        row=summary.setdefault(key,{k:v for k,v in r.items() if k!="cache_ref"})
        row["instances"]=row.get("instances",0)+1
        row["aggregate_bytes"]=row["instances"]*row["size_bytes"]
    return {"record_count":len(records),"groups":sorted(summary.values(),key=lambda r:(r["level"],r["kind"],r["size_bytes"])),
            "level_totals":[{"level":l,"aggregate_bytes":sum(r["size_bytes"] for r in records if r["level"]==l)}
                            for l in sorted({r["level"] for r in records})],
            "qualification":"OS-reported distinct cache relationships and sharing groups; not cache benchmark or raw CPUID. Shared caches counted once per native record."}

def read_cache(topology):
    try:
        if os.name!="nt" or ctypes.sizeof(ctypes.c_void_p)!=8:raise ValueError("64-bit Windows required")
        if topology.get("status")!="READY" or not topology.get("data"):raise ValueError("Core topology unavailable")
        k=ctypes.WinDLL("kernel32",use_last_error=True);fn=k.GetLogicalProcessorInformationEx
        fn.argtypes=[ctypes.c_int,ctypes.c_void_p,ctypes.POINTER(ctypes.c_uint32)];fn.restype=ctypes.c_int
        n=ctypes.c_uint32()
        if fn(2,None,ctypes.byref(n)) or ctypes.get_last_error()!=122 or not 0<n.value<=1024*1024:
            raise ValueError("Cache buffer size")
        buf=ctypes.create_string_buffer(n.value)
        if not fn(2,buf,ctypes.byref(n)) or n.value>len(buf):raise ValueError("Cache query failed")
        return result(CACHE_SOURCE,"READY",parse_cache(buf.raw[:n.value],topology["data"]),max_age=360)
    except Exception:return unavailable(CACHE_SOURCE,"Qualified cache topology unavailable",360)

def record_ranges(raw):
    if len(raw)<8 or len(raw)>4*1024*1024 or struct.unpack_from("<I",raw,4)[0]!=len(raw)-8:raise ValueError("Firmware bounds")
    pos=8;seen=set();count=0
    while pos<len(raw):
        if pos+4>len(raw) or count>=MAX_RECORDS:raise ValueError("Firmware record bounds")
        kind,n,h=struct.unpack_from("<BBH",raw,pos);count+=1
        if n<4 or pos+n>len(raw):raise ValueError("Firmware record length")
        tail=raw.find(b"\x00\x00",pos+n)
        if tail<0:raise ValueError("Firmware string bounds")
        rec=raw[pos:pos+n];pos=tail+2
        if kind in (19,20):
            if h in seen:raise ValueError("Duplicate map handle")
            seen.add(h);yield kind,h,rec
        if kind==127:return
    raise ValueError("Missing end marker")

def mapped_range(rec,ext_offset):
    if len(rec)<12:raise ValueError("Address map truncated")
    a,b=struct.unpack_from("<II",rec,4)
    if a==0xffffffff or b==0xffffffff:
        if a!=b or len(rec)<ext_offset+16:raise ValueError("Invalid extended address map")
        lo,hi=struct.unpack_from("<QQ",rec,ext_offset)
    else:lo,hi=a*1024,(b+1)*1024-1
    if hi<lo or hi-lo+1>2**60:raise ValueError("Invalid range")
    return lo,hi

def nullable_byte(v,zero_unknown=False):
    return None if v==255 or zero_unknown and v==0 else v

def parse_memory_map(raw):
    mem=parse_memory_table(raw)
    arrays={a["handle"] for a in mem["arrays"]}
    slots={int(m["slot_id"].split("-")[-1],16):m for m in mem["slots"]}
    maps={};items=[]
    for kind,h,r in record_ranges(raw):
        if kind==19:
            if len(r)<15:raise ValueError("Short Type 19")
            a=struct.unpack_from("<H",r,12)[0]
            maps[h]={"array":a,"range":mapped_range(r,15),"width":nullable_byte(r[14],True)}
        else:
            if len(r)<19:raise ValueError("Short Type 20")
            dev,am=struct.unpack_from("<HH",r,12)
            items.append((h,dev,am,r[16],r[17],r[18],mapped_range(r,19)))
    out=[];unresolved=0
    for h,dev,am,row,pos,depth,interval in items:
        if dev not in slots:continue
        slot=slots[dev];m=maps.get(am)
        if not m or m["array"] not in arrays or m["array"]!=slot["array_handle"] or slot["occupancy"]!="POPULATED":
            unresolved+=1;continue
        if interval[0]<m["range"][0] or interval[1]>m["range"][1]:
            unresolved+=1;continue
        out.append({"slot_id":slot["slot_id"],"device_locator":slot["device_locator"],
                    "map_ref":"SMBIOS-20-%04X"%h,"array_map_ref":"SMBIOS-19-%04X"%am,
                    "partition_width":m["width"],"partition_row_position":nullable_byte(row,True),
                    "interleave_position":nullable_byte(pos),"interleaved_data_depth":nullable_byte(depth),
                    "mapped_address_range_bytes":interval[1]-interval[0]+1})
    populated={m["slot_id"] for m in slots.values() if m["occupancy"]=="POPULATED"}
    mapped={r["slot_id"] for r in out}
    return {"smbios_version":mem["smbios_version"],"system_array_map_count":sum(m["array"] in arrays for m in maps.values()),
            "mapped_populated_slots":len(mapped),"populated_slots":len(populated),"unresolved_records":unresolved,"records":out,
            "coverage_complete":bool(populated) and mapped==populated and unresolved==0,
            "qualification":"Firmware Type 19/20 interleave/address mapping, joined to populated Type 17 slot identity. Interleaved address ranges may overlap; do not sum them as capacity. Not live controller channel mode, raw SPD, timings, or memory bandwidth."}

def read_memory_map():
    try:
        data=parse_memory_map(read_firmware())
        return result(MAP_SOURCE,"READY" if data["coverage_complete"] else "PARTIAL",data,max_age=360)
    except Exception:return unavailable(MAP_SOURCE,"Firmware map unavailable or inconsistent",360)

def numeric_csv(s,lo,hi):
    try:return number(float(s),lo,hi)
    except (ValueError,TypeError):return None

def pci_address(s):
    if not isinstance(s,str):return None
    m=re.fullmatch(r"([0-9a-fA-F]{4,8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])",s.strip())
    if not m:return None
    a,b,c,d=(int(x,16) for x in m.groups())
    return "%04X:%02X:%02X.%X"%(a,b,c,d)

def sanitize_nvidia_csv(raw):
    rows=[];seen=set()
    for r in csv.reader(raw.splitlines()):
        if len(r)!=8:raise ValueError("NVIDIA query field count")
        v=[x.strip() for x in r];pci=pci_address(v[0])
        if not pci or pci in seen or len(rows)>=32:raise ValueError("NVIDIA PCI identity")
        seen.add(pci)
        reasons={name:True if item=="Active" else False if item=="Not Active" else None
                 for name,item in (("board_limit",v[6]),("reliability",v[7]))}
        mask=v[5] if re.fullmatch(r"0x[0-9a-fA-F]{1,16}",v[5]) else None
        rows.append({"pci_bus_id":pci,"core_temperature_c":numeric_csv(v[1],1,150),
                     "thermal_margin_c":numeric_csv(v[2],-150,150),
                     "maximum_gpu_temperature_c":numeric_csv(v[3],1,150),
                     "memory_temperature_c":numeric_csv(v[4],1,150),
                     "clock_event_mask":mask,"named_clock_events":reasons})
    if not rows:raise ValueError("No NVIDIA records")
    return rows

def read_nvidia():
    try:
        exe=Path(os.environ["SystemRoot"])/"System32/nvidia-smi.exe"
        args=[str(exe),"--query-gpu=pci.bus_id,temperature.gpu,temperature.gpu.tlimit,temperature.gpu_max,temperature.memory,clocks_event_reasons.active,clocks_event_reasons.board_limit,clocks_event_reasons.reliability","--format=csv,noheader,nounits"]
        p=run_external(args,capture_output=True,timeout=4,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if p.returncode or len(p.stdout)>32768:raise ValueError("NVIDIA query failed")
        rows=sanitize_nvidia_csv(p.stdout.decode("utf-8","strict"))
        return result(NVIDIA_SOURCE,"READY",{"devices":rows,"qualification":"Driver-reported named event states and temperature margin; distinct PCI identity. Unavailable values are not inferred."},max_age=75)
    except Exception:return unavailable(NVIDIA_SOURCE,"Named NVIDIA fields unavailable",75)

ACPI_SCRIPT=r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$rows=@(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -OperationTimeoutSec 3 |
 Select-Object -First 64 -Property InstanceName,CurrentTemperature,CriticalTripPoint,PassiveTripPoint,Active)
ConvertTo-Json -InputObject $rows -Depth 3 -Compress
"""
def thermal_c(v):
    n=number(v,1,10000)
    return round(n/10-273.15,2) if n is not None and -50<=n/10-273.15<=150 else None
def sanitize_acpi(raw):
    if not isinstance(raw,list):raise ValueError("ACPI response invalid")
    rows=[];seen=set()
    for r in raw[:64]:
        if not isinstance(r,dict):continue
        ident=clean_text(r.get("InstanceName"))
        if not ident or ident in seen:raise ValueError("ACPI zone identity missing/collision")
        seen.add(ident)
        rows.append({"zone_ref":ref("acpi-zone",ident),"temperature_c":thermal_c(r.get("CurrentTemperature")),
                     "critical_trip_c":thermal_c(r.get("CriticalTripPoint")),"passive_trip_c":thermal_c(r.get("PassiveTripPoint")),
                     "active":boolean(r.get("Active"))})
    return rows
def read_acpi():
    try:
        exe=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        rows=sanitize_acpi(bounded_json([str(exe),"-NoProfile","-NonInteractive","-Command",ACPI_SCRIPT],10))
        return result(ACPI_SOURCE,"READY" if rows else "UNAVAILABLE",{"zones":rows,"qualification":"Firmware-reported ACPI thermal zones; physical sensor location is NOT assigned to CPU, board, VRM or DIMM."},max_age=150)
    except Exception:return unavailable(ACPI_SOURCE,"No readable ACPI thermal zones",150)


class ExtendedCache:
    """One existing slow-loop writer, with hardware sources only."""
    def __init__(self, clock=time.monotonic, stop=None):
        self.stop = stop
        self.clock = clock
        self.next_due = {}
        self.value = {}

    def refresh(self):
        readers = [
            ("provider_versions", 300, VERSION_SOURCE, read_versions),
            ("topology", 300, TOPOLOGY_SOURCE, read_topology),
            ("processor_clocks", 15, CLOCK_SOURCE, lambda: read_processor_clocks(self.value.get("topology", {}))),
            ("cpu_cache", 300, CACHE_SOURCE, lambda: read_cache(self.value.get("topology", {}))),
            ("memory_map", 300, MAP_SOURCE, read_memory_map),
            ("platform_details", 300, PLATFORM_SOURCE, read_platform),
            ("gpu_capabilities", 300, GPU_CAP_SOURCE, read_gpu_capabilities),
            ("storage", 60, STORAGE_SOURCE, read_storage),
            ("nvidia_extended", 15, NVIDIA_SOURCE, read_nvidia),
            ("acpi", 60, ACPI_SOURCE, read_acpi),
        ]
        for key, interval, source, reader in readers:
            if self.stop is not None and self.stop.is_set():
                break
            if self.clock() < self.next_due.get(key, 0):
                continue
            try:
                self.value[key] = reader()
            except Exception:
                self.value[key] = unavailable(source, "Provider failed; no values inferred")
            self.next_due[key] = self.clock() + interval
        return {"schema": "deus-task-manager/extended-observer/v3", "revision": 10,
                "providers": dict(self.value),
                "boundaries": {"portable": True, "work_integrations": "NOT_CONFIGURED",
                    "cpu_identity": "NO_BUNDLED_CPUID_RUNTIME",
                    "raw_spd": "NOT_ACQUIRED", "board_dimm_sensors": "PROVIDER_DEPENDENT"}}
