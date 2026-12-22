"""Processor time, IO, connections and watched-folder events of running services.

    python watchlive.py <plugin/cli folder> <seconds> <pid>:<port>:<review folder, ':' written as '|'>...

Reads only: process counters, the connection table and folder notices.
"""
import ctypes, sys, time, threading, collections, subprocess, os
from ctypes import wintypes
sys.path.insert(0, sys.argv[1]); import dirwatch
k = ctypes.WinDLL("kernel32", use_last_error=True)
k.OpenProcess.restype = wintypes.HANDLE
class IO(ctypes.Structure):
    _fields_=[(n,ctypes.c_ulonglong) for n in ("rop","wop","oop","rb","wb","ob")]
class TE(ctypes.Structure):
    _fields_=[("size",wintypes.DWORD),("usage",wintypes.DWORD),("tid",wintypes.DWORD),("pid",wintypes.DWORD),("base",ctypes.c_long),("delta",ctypes.c_long),("flags",wintypes.DWORD)]
def ft(x): return (x.dwHighDateTime<<32|x.dwLowDateTime)/1e7
def threads(pid):
    snap=k.CreateToolhelp32Snapshot(4,0); e=TE(); e.size=ctypes.sizeof(e); out={}
    ok=k.Thread32First(wintypes.HANDLE(snap),ctypes.byref(e))
    while ok:
        if e.pid==pid:
            h=k.OpenThread(0x0840,False,e.tid)
            if h:
                c,x,kk,u=[wintypes.FILETIME() for _ in range(4)]
                k.GetThreadTimes(wintypes.HANDLE(h),*map(ctypes.byref,(c,x,kk,u)))
                cyc=ctypes.c_ulonglong(); k.QueryThreadCycleTime(wintypes.HANDLE(h),ctypes.byref(cyc))
                out[e.tid]=(ft(kk)+ft(u),cyc.value); k.CloseHandle(wintypes.HANDLE(h))
        ok=k.Thread32Next(wintypes.HANDLE(snap),ctypes.byref(e))
    k.CloseHandle(wintypes.HANDLE(snap)); return out
def proc(pid):
    h=k.OpenProcess(0x1000,False,pid); c,x,kk,u=[wintypes.FILETIME() for _ in range(4)]
    k.GetProcessTimes(wintypes.HANDLE(h),*map(ctypes.byref,(c,x,kk,u)))
    io=IO(); k.GetProcessIoCounters(wintypes.HANDLE(h),ctypes.byref(io))
    cyc=ctypes.c_ulonglong(); k.QueryProcessCycleTime(wintypes.HANDLE(h),ctypes.byref(cyc))
    k.CloseHandle(wintypes.HANDLE(h)); return ft(kk)+ft(u),ft(kk),io.rop,io.wop,io.oop,io.rb,cyc.value
def ports(pids_ports):
    out=subprocess.run(["netstat","-ano","-p","TCP"],capture_output=True,text=True).stdout
    found=set()
    for line in out.splitlines():
        p=line.split()
        if len(p)>=4 and p[0]=="TCP":
            for port in pids_ports:
                if p[1]==f"127.0.0.1:{port}" and p[2]!="0.0.0.0:0": found.add((port,p[2]))
    return found
seconds=float(sys.argv[2]); spec=[a.split(":") for a in sys.argv[3:]]  # pid:port:folder
events=collections.Counter(); times=collections.defaultdict(list); t0=time.monotonic()
def watch(port, folder):
    w=dirwatch.FolderWatch(); w.add(folder)
    while True:
        for f,n in w.wait(1):
            events[(port,n)]+=1
for pid,port,folder in spec: threading.Thread(target=watch,args=(port,folder.replace("|",":")),daemon=True).start()
start={p:(proc(int(p)),threads(int(p))) for p,_,_ in spec}
seen=ports([s[1] for s in spec]); new=collections.Counter()
while time.monotonic()-t0<seconds:
    time.sleep(1)
    now=ports([s[1] for s in spec])
    for c in now-seen: new[c[0]]+=1
    seen|=now
el=time.monotonic()-t0
for pid,port,folder in spec:
    a,ta=start[pid]; b=proc(int(pid)); tb=threads(int(pid))
    print(f"pid {pid} port {port}: over {el:.0f}s cpu={b[0]-a[0]:.3f}s (kernel {b[1]-a[1]:.3f}) = {(b[0]-a[0])*60/el:.3f}s/min readops={b[2]-a[2]} writeops={b[3]-a[3]} otherops={b[4]-a[4]} readKB={(b[5]-a[5])/1024:.0f} cycles={(b[6]-a[6])/1e6:.0f}M new_connections={new[port]}")
    for tid,(cpu,cyc) in tb.items():
        base=ta.get(tid,(0,0))
        if cyc-base[1]>0: print(f"   thread {tid}{'' if tid in ta else ' (new)'} cpu={cpu-base[0]:.3f}s cycles={(cyc-base[1])/1e6:.1f}M")
    print("   threads", len(ta), "->", len(tb), "events:", sorted([(n,c) for (p,n),c in events.items() if p==port], key=lambda x:-x[1])[:25])
