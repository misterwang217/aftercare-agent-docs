"""Exercise a genuinely late goal worker without calling external services."""
import shutil
import sys
import socket
import threading
from pathlib import Path
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(root/"src"),str(root/"scripts")]
import commerce_portal
import phase1
import run_phase1 as runner
import shopping_goals
import shopping_goal_demo
from shopping_goal_model import offline_completion
from phase1_score import read, dual


def main(folder):
    folder.mkdir(parents=True)
    path = folder/"demo.sqlite"
    shutil.copyfile(runner.BASE/"core-v2.sqlite",path)
    runner.goals, runner.demo = shopping_goals, shopping_goal_demo
    trace=phase1.Trace(folder,"A","slow-worker")
    log=[]
    gate=threading.Event()

    def delayed(messages, tools, **kwargs):
        if not gate.wait(5):
            raise TimeoutError()
        return offline_completion(messages, tools)

    server = commerce_portal.CommerceServer
    def inject(*args, **kwargs):
        return server(*args, complete=delayed, **kwargs)

    release=threading.Timer(4,gate.set)
    with patch.object(commerce_portal,"CommerceServer",inject), trace.turn(), \
            patch.object(socket.socket,"connect",side_effect=AssertionError("offline")):
        release.start()
        try:
            runner.replay(path,"X01",None,log,trace)
        finally:
            gate.set()
            release.join()
    with shopping_goal_demo.connect(path) as db:
        final=runner.state(db,"BUY-001")
    runner.save(folder/"state_final.json", final)
    runner.save(folder/"dialog.json", log)
    result=dual(read(folder/"state_at_deadline.json"),final,trace.finished.is_set())
    print(result)
    assert result==("fail","pass")


if __name__=="__main__":
    main(Path(sys.argv[1]))
