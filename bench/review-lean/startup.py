"""Wall time, processor time and peak working set of short processes.

    python startup.py "[('name', [argv...]), ...]" [cwd]
"""
import subprocess, time, statistics, sys, os, ctypes
from ctypes import wintypes
k=ctypes.WinDLL("kernel32"); psapi=ctypes.WinDLL("psapi")
class PMC(ctypes.Structure):
    _fields_=[("cb",wintypes.DWORD),("pf",wintypes.DWORD)]+[(n,ctypes.c_size_t) for n in ("peak","ws","a","b","c","d","priv","peakpriv","pu")]
def run(argv,n=15,**kw):
    wall=[];cpu=[];mem=[]
    for i in range(n):
        t=time.perf_counter(); p=subprocess.Popen(argv,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**kw); p.wait(); wall.append((time.perf_counter()-t)*1000)
        h=wintypes.HANDLE(int(p._handle)); c,x,kk,u=[wintypes.FILETIME() for _ in range(4)]
        k.GetProcessTimes(h,*map(ctypes.byref,(c,x,kk,u))); cpu.append(((kk.dwLowDateTime+u.dwLowDateTime))/1e4)
        m=PMC(); m.cb=ctypes.sizeof(m); psapi.GetProcessMemoryInfo(h,ctypes.byref(m),m.cb); mem.append(m.peak/1048576)
    return statistics.median(wall), statistics.mean(cpu), statistics.median(mem)
for name,argv in [(a,b) for a,b in eval(sys.argv[1])]:
    w,c,m=run(argv,cwd=sys.argv[2] if len(sys.argv)>2 else None)
    print(f"{name:50} wall {w:7.1f} ms  cpu {c:6.1f} ms  peak ws {m:5.1f} MB")
