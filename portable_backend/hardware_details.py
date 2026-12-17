"""Additional read-only Windows/NVIDIA capabilities, never hardware controls."""
import csv
import ctypes
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from hardware_inventory import bounded_json, clean_text, number, stamp
from portable_common import pci_address
from portable_subprocess import run_external

CPU_SOURCE="Windows IsProcessorFeaturePresent"
PLATFORM_SOURCE="Windows CIM processor, BIOS, PCI and physical adapter inventory"
GPU_SOURCE="NVIDIA nvidia-smi capability queries"
FEATURES={"MMX":3,"SSE":6,"SSE2":10,"NX enabled":12,"SSE3":13,"XSAVE enabled":17,
          "Second-level address translation":20,"Firmware virtualization available":21,
          "SSSE3":36,"SSE4.1":37,"SSE4.2":38,"AVX":39,"AVX2":40,"AVX512F":41}
PCI_ID=re.compile(r"PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})(?:&SUBSYS_([0-9A-F]{8}))?(?:&REV_([0-9A-F]{2}))?",re.I)
CLASSES={"System","HDC","SCSIAdapter","Net","Display"}
MEDIA={0:"Unknown",1:"Connected",2:"Disconnected"}
def result(source,status,data=None,reason=None,max_age=360):
    return {"source":source,"status":status,"sampled_at":stamp(),"data":data,
            "reason":reason,"max_age_seconds":max_age}
def read_cpu_features():
    try:
        if os.name!="nt":raise OSError("Windows required")
        f=ctypes.WinDLL("kernel32").IsProcessorFeaturePresent
        f.argtypes=[ctypes.c_uint32];f.restype=ctypes.c_int
        # False means OS does not report availability; not silicon absence.
        flags={k:bool(f(v)) for k,v in FEATURES.items()}
        return result(CPU_SOURCE,"READY",{"features":flags,"qualification":
             "Windows-reported instruction and firmware feature availability. A false result is not proof that the silicon lacks a feature."})
    except Exception:
        return result(CPU_SOURCE,"UNAVAILABLE",reason="OS feature query unavailable")

SCRIPT=r"""
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[System.Text.UTF8Encoding]::new($false)
$out=[ordered]@{}
try {
 $out.cpu=@(Get-CimInstance Win32_Processor -OperationTimeoutSec 4 |
 Select-Object -First 32 Architecture,AddressWidth,DataWidth,VirtualizationFirmwareEnabled,VMMonitorModeExtensions,SecondLevelAddressTranslationExtensions)
 $out.cpu_status='READY'
} catch {$out.cpu=@();$out.cpu_status='UNAVAILABLE'}
try {
 $out.bios=@(Get-CimInstance Win32_BIOS -OperationTimeoutSec 4 | Select-Object -First 8 @{n='release_date';e={if($_.ReleaseDate){$_.ReleaseDate.ToString('yyyy-MM-dd')}}})
 $out.bios_status='READY'
} catch {$out.bios=@();$out.bios_status='UNAVAILABLE'}
try {
 $out.pci=@(Get-CimInstance Win32_PnPEntity -Filter "PNPClass='System' OR PNPClass='HDC' OR PNPClass='SCSIAdapter' OR PNPClass='Net' OR PNPClass='Display'" -OperationTimeoutSec 5 |
 Where-Object {$_.PNPDeviceID -like 'PCI\*'} |
 Select-Object -First 129 Name,PNPClass,@{n='HardwareId';e={@($_.HardwareID)[0]}},Status)
 $out.pci_status='READY'
} catch {$out.pci=@();$out.pci_status='UNAVAILABLE'}
try {
 $out.nic=@(Get-CimInstance -Namespace root/StandardCimv2 -ClassName MSFT_NetAdapter -Filter 'HardwareInterface=TRUE' -OperationTimeoutSec 4 |
 Select-Object -First 33 InterfaceDescription,TransmitLinkSpeed,ReceiveLinkSpeed,MediaConnectState)
 $out.nic_status='READY'
} catch {$out.nic=@();$out.nic_status='UNAVAILABLE'}
ConvertTo-Json -InputObject $out -Depth 4 -Compress
"""
def uint(v,lo=0,hi=2**53-1):
    return v if type(v) is int and lo<=v<=hi else None
def boolean(v):
    return v if type(v) is bool else None
def text(v):
    return clean_text(v) if isinstance(v,str) else None
def section(raw,key,limit,project):
    rows=raw.get(key)
    if raw.get(key+"_status")!="READY" or not isinstance(rows,list):
        return {"status":"UNAVAILABLE","records":[],"truncated":False}
    out=[]
    for r in rows[:limit]:
        if not isinstance(r,dict):continue
        row=project(r)
        if row is not None:out.append(row)
    return {"status":"READY" if out or not rows else "PARTIAL","records":out,"truncated":len(rows)>limit}
def project_cpu(r):
    return {"architecture_code":uint(r.get("Architecture"),0,65535),
            "address_width_bits":uint(r.get("AddressWidth"),1,128),
            "data_width_bits":uint(r.get("DataWidth"),1,128),
            "virtualization_firmware_enabled":boolean(r.get("VirtualizationFirmwareEnabled")),
            "vm_monitor_mode_reported":boolean(r.get("VMMonitorModeExtensions")),
            "second_level_translation_reported":boolean(r.get("SecondLevelAddressTranslationExtensions"))}
def project_bios(r):
    v=r.get("release_date")
    return {"release_date":v if isinstance(v,str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}",v) else None}
def project_pci(r):
    raw=r.get("HardwareId")
    m=PCI_ID.fullmatch(raw) if isinstance(raw,str) and len(raw)<128 else None
    if not m or r.get("PNPClass") not in CLASSES:return None
    ven,dev,sub,rev=m.groups()
    return {"name":text(r.get("Name")),"device_class":r["PNPClass"],"vendor_id":ven.upper(),
            "device_id":dev.upper(),"subsystem_id":sub.upper() if sub else None,
            "revision":rev.upper() if rev else None,"reported_status":text(r.get("Status"))}
def project_nic(r):
    # No MAC, GUID, hostname, IP, or connection name.
    name=text(r.get("InterfaceDescription"))
    if not name:return None
    state=MEDIA.get(uint(r.get("MediaConnectState"),0,2),"Unknown")
    return {"description":name,"media_state":state,
            "transmit_bps":uint(r.get("TransmitLinkSpeed"),1) if state=="Connected" else None,
            "receive_bps":uint(r.get("ReceiveLinkSpeed"),1) if state=="Connected" else None}
def project_platform(raw):
    if not isinstance(raw,dict):raise ValueError("Invalid CIM result")
    groups={k:section(raw,k,n,fn) for k,n,fn in [
        ("cpu",32,project_cpu),("bios",8,project_bios),("pci",128,project_pci),("nic",32,project_nic)]}
    # Identical hardware-ID rows can represent multiple real controller instances.
    counts={}
    for r in groups["pci"]["records"]:
        k=json.dumps(r,sort_keys=True);counts[k]=counts.get(k,0)+1
    groups["pci"]["records"]=[dict(json.loads(k),reported_instances=v) for k,v in counts.items()]
    return {"groups":groups,"qualification":"OS-reported hardware identifiers and link rates; PCI hardware IDs are not unique instance IDs. No physical bus transactions, serials or MAC addresses."}
def read_platform():
    try:
        exe=Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
        d=project_platform(bounded_json([str(exe),"-NoProfile","-NonInteractive","-Command",SCRIPT],24))
        states=[v["status"] for v in d["groups"].values()]
        return result(PLATFORM_SOURCE,"READY" if all(v=="READY" for v in states) else "PARTIAL" if any(v!="UNAVAILABLE" for v in states) else "UNAVAILABLE",d)
    except Exception:return result(PLATFORM_SOURCE,"UNAVAILABLE",reason="Bounded platform inventory failed")
def parse_gpu_csv(raw):
    out=[];seen=set()
    for r in csv.reader(raw.splitlines()):
        if len(r)!=8 or len(out)>=32:raise ValueError("Unexpected capability record")
        pci,ps,gr,sm,mem,gen,width,bios=[v.strip() for v in r]
        p=pci_address(pci)
        if not p or p in seen:raise ValueError("PCI identity missing or duplicated")
        seen.add(p)
        def n(v,lo,hi):
            try:return number(int(v),lo,hi)
            except (ValueError,TypeError):return None
        out.append({"pci_bus_id":p,"pstate_at_sample":ps if re.fullmatch(r"P\d{1,2}",ps) else None,
                    "maximum_graphics_clock_mhz":n(gr,1,100000),"maximum_sm_clock_mhz":n(sm,1,100000),
                    "maximum_memory_clock_mhz":n(mem,1,100000),"maximum_link_generation":n(gen,1,16),
                    "maximum_link_width":n(width,1,128),"vbios_version":bios if re.fullmatch(r"[A-Fa-f0-9.]{1,64}",bios) else None})
    if not out:raise ValueError("No NVIDIA records")
    return out
def read_gpu_capabilities():
    try:
        exe=Path(os.environ["SystemRoot"])/"System32/nvidia-smi.exe"
        cmd=[str(exe),"--query-gpu=pci.bus_id,pstate,clocks.max.graphics,clocks.max.sm,clocks.max.memory,pcie.link.gen.max,pcie.link.width.max,vbios_version","--format=csv,noheader,nounits"]
        p=run_external(cmd,capture_output=True,timeout=5,check=False,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if p.returncode!=0 or len(p.stdout)>32768:raise ValueError("NVIDIA query failed")
        return result(GPU_SOURCE,"READY",{"devices":parse_gpu_csv(p.stdout.decode("utf-8","strict")),
              "qualification":"Driver-reported maximum supported clocks/link capability, not guaranteed sustained boost, factory base clock, measured effective frequency or a tuning target."})
    except Exception:return result(GPU_SOURCE,"UNAVAILABLE",reason="Driver capability query unavailable")
if __name__=="__main__":
    print(json.dumps({"cpu_features":read_cpu_features(),"platform_details":read_platform(),"gpu_capabilities":read_gpu_capabilities()},allow_nan=False))
