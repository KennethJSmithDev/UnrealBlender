from pathlib import Path
import os,runpy,unreal as u
q=Path(__file__).resolve().parent
failed=[]
for src,dest,out in [("live02","Qualification02","ue-cold02.json"),("live03","Qualification03","ue-pass03.json")]:
    os.environ["BRIDGE_QUAL_BUNDLE"]=str(q/src/"BridgeVest.uebridge")
    os.environ["BRIDGE_QUAL_ASSETS"]="/Game/"+dest
    os.environ["BRIDGE_QUAL_RESULT"]=str(q/src/out)
    try: runpy.run_path(str(q/"verify_ue.py"),run_name="__main__")
    except Exception as e:
        failed.append((src,str(e)))
if failed:raise RuntimeError(str(failed))
