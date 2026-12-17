"""Additional optional NVML readbacks on the existing GPUControl sampler.
No setters, no independent thread, no NVML init/shutdown inside the sampler."""
import ctypes
import datetime as dt
import math

SOURCE="NVIDIA NVML read-only optional queries"
# Known masks from the installed pynvml wrapper and documented NVML legacy
# constants. Preserve all newer/unmapped bits rather than guessing their meaning.
CLOCK_REASONS={1:"GPU idle",2:"Application clocks",4:"Software power cap",8:"Hardware slowdown",
               16:"Sync boost",32:"Software thermal slowdown",64:"Hardware thermal slowdown",
               128:"Hardware power brake",256:"Display clock setting"}

def stamp():
    return dt.datetime.now(dt.timezone.utc).isoformat()

def field(value=None,unit="",status="READY",qualification="",reason=None):
    return {"value":value,"unit":unit,"status":status,"qualification":qualification,"reason":reason}

def numeric(v,lo=0,hi=1e15):
    if type(v) not in (float,int) or not lo<=v<=hi or not math.isfinite(v):
        raise ValueError("Invalid numeric reading")
    return v

def failure(exc,unit,qualification=""):
    name=type(exc).__name__
    if isinstance(exc,AttributeError) or name in ("NVMLError_NotSupported","NVMLError_FunctionNotFound"):
        state="UNSUPPORTED"
    elif name=="NVMLError_NoPermission":state="PERMISSION_DENIED"
    elif name=="NVMLError_GpuIsLost":state="DEVICE_OFFLINE"
    else:state="ERROR"
    return field(None,unit,state,qualification,name)

def query(fn,unit="",qualification="",transform=lambda x:x):
    try:return field(transform(fn()),unit,"READY",qualification)
    except Exception as e:return failure(e,unit,qualification)

def decode_reasons(mask):
    mask=numeric(mask,0,2**64-1)
    if type(mask)!=int:raise ValueError("Non-integral bitmask")
    known=[label for bit,label in CLOCK_REASONS.items() if mask&bit]
    unknown=mask&~sum(CLOCK_REASONS)
    return {"mask_hex":"0x%X"%mask,"known_reasons":known,
            "unmapped_mask_hex":"0x%X"%unknown if unknown else None,
            "text":", ".join(known+["Unmapped bits 0x%X"%unknown] if unknown else known) if mask else "No active reported clock event"}

def field_temperature(n,h):
    code=getattr(n,"NVML_FI_DEV_MEMORY_TEMP")
    rows=n.nvmlDeviceGetFieldValues(h,[code])
    if len(rows)!=1 or rows[0].fieldId!=code:raise ValueError("Field identity mismatch")
    f=rows[0];n._nvmlCheckReturn(f.nvmlReturn)
    members={"NVML_VALUE_TYPE_DOUBLE":"dVal","NVML_VALUE_TYPE_UNSIGNED_INT":"uiVal",
             "NVML_VALUE_TYPE_UNSIGNED_LONG":"ulVal","NVML_VALUE_TYPE_UNSIGNED_LONG_LONG":"ullVal",
             "NVML_VALUE_TYPE_SIGNED_LONG_LONG":"sllVal"}
    member=next((name for key,name in members.items() if getattr(n,key,None)==f.valueType),None)
    if member is None:raise ValueError("Unsupported NVML value type")
    return numeric(getattr(f.value,member),1,150)

def fan_rpm(n,h,index):
    # Installed Python wrapper accepts only handle and hardcodes index 0.
    # Use the documented versioned struct and check C API status for each fan.
    info=n.c_nvmlFanSpeedInfo_t()
    info.version=n.nvmlFanSpeedInfo_v1
    info.fan=index
    fn=n._nvmlGetFunctionPointer("nvmlDeviceGetFanSpeedRPM")
    n._nvmlCheckReturn(fn(h,ctypes.byref(info)))
    if info.fan!=index:raise ValueError("Fan index mismatch")
    return numeric(info.speed,0,100000)

def read_extended_gpu(handle,n=None):
    if n is None:
        import pynvml as n
    h=handle;at=stamp()
    q=lambda name,args,unit,qual,transform=lambda x:numeric(x):query(lambda:getattr(n,name)(h,*args),unit,qual,transform)
    values={}
    values["sm_clock_mhz"]=q("nvmlDeviceGetClockInfo",(n.NVML_CLOCK_SM,),"MHz","Driver-reported SM clock, not effective cycles",lambda v:numeric(v,0,100000))
    values["configured_power_limit_w"]=q("nvmlDeviceGetPowerManagementLimit",(),"W","Configured driver limit, not consumed power",lambda v:numeric(v)/1000)
    values["enforced_power_limit_w"]=q("nvmlDeviceGetEnforcedPowerLimit",(),"W","Driver-enforced limit, not consumed power",lambda v:numeric(v)/1000)
    for key,fun in (("pcie_generation","nvmlDeviceGetCurrPcieLinkGeneration"),("pcie_width","nvmlDeviceGetCurrPcieLinkWidth")):
        values[key]=q(fun,(),"","Negotiated link at sample",lambda v:numeric(v,1,128))
    # NVML reports kB/s for a short provider-defined measurement window.
    for key,enum in (("pcie_tx_kbs","NVML_PCIE_UTIL_TX_BYTES"),("pcie_rx_kbs","NVML_PCIE_UTIL_RX_BYTES")):
        values[key]=query(lambda:n.nvmlDeviceGetPcieThroughput(h,getattr(n,enum)),"kB/s","NVML short-window throughput",numeric)
    for key,fun in (("encoder_percent","nvmlDeviceGetEncoderUtilization"),("decoder_percent","nvmlDeviceGetDecoderUtilization")):
        def transform(v):
            if not isinstance(v,(list,tuple)) or len(v)!=2:raise ValueError("Engine utilization format")
            return numeric(v[0],0,100)
        values[key]=q(fun,(),"%","NVML engine utilization",transform)
    values["clock_event"]=q("nvmlDeviceGetCurrentClocksEventReasons",(),"","Current driver bitmask; unmapped bits preserved",decode_reasons)
    values["memory_temperature_c"]=query(lambda:field_temperature(n,h),"C","NVML memory temperature field, not guessed junction temperature")
    values["hotspot_temperature_c"]=field(None,"C","NOT_ACQUIRED","No qualified GPU hotspot provider")
    values["core_voltage_v"]=field(None,"V","NOT_ACQUIRED","No qualified voltage provider")
    fan_count=q("nvmlDeviceGetNumFans",(),"","Reported fan count",lambda v:numeric(v,0,16))
    fans=[]
    if fan_count["status"]=="READY" and type(fan_count["value"])==int:
        for i in range(fan_count["value"]):
            fans.append({"index":i,"intended_rpm":query(lambda i=i:fan_rpm(n,h,i),"RPM",
                         "Driver-reported intended RPM, NOT a measured tachometer reading")})
    return {"schema":"deus-task-manager/extended-gpu/v3","source":SOURCE,"sampled_at":at,
            "status":"READY" if any(f["status"]=="READY" for f in values.values()) else "UNAVAILABLE",
            "fields":values,"fan_count":fan_count,"fans":fans}

if __name__=="__main__":
    import json,pynvml as n
    n.nvmlInit()
    try:print(json.dumps(read_extended_gpu(n.nvmlDeviceGetHandleByIndex(0),n),allow_nan=False))
    finally:n.nvmlShutdown()
