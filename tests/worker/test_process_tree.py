import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from your_singer_ml import process_tree

# 孫プロセスを起動して自分のPIDを書き出し、待ち続ける親。
PARENT = (
    "import subprocess,sys,time;"
    "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
    "open(sys.argv[1],'w').write(str(c.pid));time.sleep(60)"
)


def alive(pid: int) -> bool:
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True
        ).stdout
        return str(pid) in out
    try:
        import os

        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


# {
#   責務: [ProcessTreeTests: タイムアウト時に子孫プロセスまで回収され、失敗種別が記録されることを確認する]
# }
class ProcessTreeTests(unittest.TestCase):
    def test_timeout_reclaims_grandchild_and_raises_timeout_error(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            with self.assertRaises(TimeoutError):
                process_tree.run_reclaiming(
                    [sys.executable, "-c", PARENT, str(pid_file)], timeout=3
                )
            self.assertTrue(pid_file.is_file())
            child = int(pid_file.read_text())
            deadline = time.monotonic() + 5
            while alive(child) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(child), "孫プロセスが残っています")

    def test_a_grandchild_left_after_the_parent_exits_normally_is_reclaimed(self):
        # 親が孫を残したまま正常終了しても、孫は残らない(Windows: Job Object、POSIX: killpg)。
        leaving_parent = (
            "import subprocess,sys;"
            "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "open(sys.argv[1],'w').write(str(c.pid))"
        )
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            result = process_tree.run_reclaiming(
                [sys.executable, "-c", leaving_parent, str(pid_file)], timeout=30
            )
            self.assertEqual(result.returncode, 0)
            child = int(pid_file.read_text())
            deadline = time.monotonic() + 5
            while alive(child) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(alive(child), "親の正常終了後に孫プロセスが残っています")

    def test_normal_exit_returns_the_exit_code(self):
        result = process_tree.run_reclaiming(
            [sys.executable, "-c", "raise SystemExit(3)"], timeout=30
        )
        self.assertEqual(result.returncode, 3)

    def test_failure_is_classified_and_recorded_without_a_result_file(self):
        self.assertEqual(process_tree.classify(KeyboardInterrupt()), "canceled")
        self.assertEqual(process_tree.classify(TimeoutError()), "timeout")
        self.assertEqual(process_tree.classify(RuntimeError()), "failed")
        with tempfile.TemporaryDirectory() as directory:
            process_tree.record_failure(Path(directory) / "out", "timeout", "理由")
            record = json.loads(
                (Path(directory) / "out" / "run_failure.json").read_text(encoding="utf-8")
            )
            self.assertEqual(record, dict(kind="timeout", message="理由"))
            self.assertFalse((Path(directory) / "out" / "result.json").exists())

    # {
    #   責務: [test_timeout_stops_a_sleeping_trainer_without_children: 子を起動しない眠るだけのTrainerが、タイムアウトで停止することを確認する]
    # }
    def test_timeout_stops_a_sleeping_trainer_without_children(self):
        sleeping_trainer = (
            "import os,sys,time;open(sys.argv[1],'w').write(str(os.getpid()));time.sleep(60)"
        )
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "trainer.pid"
            with self.assertRaises(TimeoutError):
                process_tree.run_reclaiming(
                    [sys.executable, "-c", sleeping_trainer, str(pid_file)], timeout=2
                )
            trainer = int(pid_file.read_text())
            self.assertTrue(wait_until_dead(trainer), "タイムアウト後に眠るTrainerが残っています")

    # {
    #   責務: [test_kill_tree_returns_quickly_when_the_leader_is_an_unreaped_zombie: 終了済みで未回収(ゾンビ)のleaderを持つグループを、kill_treeが猶予を待たずに回収することを確認する]
    #   処理: [子を残して即終了するleaderを起動し、終了を待ってから kill_tree の所要時間と子孫の生存を確認する]
    #   補足: [POSIX専用。修正前は killpg(0) がゾンビleaderを生存扱いにして猶予の5秒を毎回待っていた]
    # }
    @unittest.skipIf(sys.platform == "win32", "POSIXのプロセスグループ回収のみ対象")
    def test_kill_tree_returns_quickly_when_the_leader_is_an_unreaped_zombie(self):
        leader_leaving_child = (
            "import subprocess,sys;"
            "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
            "open(sys.argv[1],'w').write(str(c.pid))"
        )
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            process = subprocess.Popen(
                [sys.executable, "-c", leader_leaving_child, str(pid_file)],
                start_new_session=True,
            )
            # waitid(WNOWAIT)で終了だけを待ち、leaderを回収しない(ゾンビのまま残す)。
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                    break
                time.sleep(0.05)
            self.assertTrue(pid_file.is_file(), "子プロセスが起動しませんでした")
            child = int(pid_file.read_text())

            started = time.monotonic()
            process_tree.kill_tree(process)
            elapsed = time.monotonic() - started

            self.assertLess(elapsed, process_tree.KILL_GRACE_SECONDS - 2, "猶予を待ちすぎています")
            self.assertIsNotNone(process.returncode, "leaderが回収されていません")
            self.assertTrue(wait_until_dead(child), "kill_tree後に子孫が残っています")


# 作業者(worker)の代わりに Trainer 相当を起動する補助プログラム。Trainer は孫(sleep相当)を起動し、
# 自分・孫のPIDを書き出してから待ち続ける。作業者は run_reclaiming の戻りを待つだけで、外からSIGINT/SIGKILLされる。
WORKER_HELPER = (
    "import sys;from your_singer_ml import process_tree as pt;"
    "pt.run_reclaiming([sys.executable,'-c',sys.argv[2],sys.argv[1]],timeout=None)"
)
TRAINER_WITH_GRANDCHILD = (
    "import os,subprocess,sys,time;"
    "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
    "open(sys.argv[1],'w').write(f'{os.getpid()} {c.pid}');time.sleep(60)"
)
# SIGTERMを例外(SystemExit)へ変換して作業者を終了させる補助プログラム。停止要求を取消と同じ経路で回収できるかを確認する。
WORKER_HELPER_SIGTERM_AS_EXIT = (
    "import signal,sys;signal.signal(signal.SIGTERM,lambda *a:sys.exit(143));"
    "from your_singer_ml import process_tree as pt;"
    "pt.run_reclaiming([sys.executable,'-c',sys.argv[2],sys.argv[1]],timeout=None)"
)
# 作業者本体(main.py の main)を既定の SIGTERM 設定のまま動かす補助プログラム。
# 探針コマンド probe を登録し、要求を受けると Trainer 相当を run_reclaiming で起動する。要求は stdin から渡す。
WORKER_ENTRY_PROBE = (
    "import sys,types;from your_singer_ml import main as m,process_tree as pt;"
    "probe=types.ModuleType('your_singer_ml.probe');"
    "probe.run=lambda payload:pt.run_reclaiming([sys.executable,'-c',sys.argv[2],sys.argv[1]],timeout=None);"
    "sys.modules['your_singer_ml.probe']=probe;m.COMMANDS['probe']=('probe','run');m.main()"
)


def wait_until_dead(pid: int, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while alive(pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    return not alive(pid)


# {
#   責務: [WorkerAbnormalExitTests: 作業者がキャンセル・異常終了したときにTrainerの子孫が残らないことを、実プロセスで確認する(POSIX専用)]
#   補足: [Windowsの停止方式(taskkill /T・Job Object)は本環境では検証していない。ここはLinuxでのみ実行する]
# }
@unittest.skipIf(sys.platform == "win32", "Windowsの停止方式はこの環境では未検証(Linuxのみ実行)")
class WorkerAbnormalExitTests(unittest.TestCase):
    # {
    #   責務: [start_worker: 作業者補助プログラムを起動し、Trainerと孫のPIDが書かれるまで待つ]
    #   引数: [directory: PIDファイルを置く一時ディレクトリ, helper: 作業者の起動コード(省略時は WORKER_HELPER)]
    #   戻り値: [(作業者のPopen, PIDファイルのPath)]
    #   エラー: [10秒以内にPIDが書かれなければ失敗として報告する]
    # }
    def start_worker(
        self, directory: str, helper: str = WORKER_HELPER, request: str | None = None
    ) -> tuple[subprocess.Popen, Path]:
        pid_file = Path(directory) / "tree.pid"
        worker = subprocess.Popen(
            [sys.executable, "-c", helper, str(pid_file), TRAINER_WITH_GRANDCHILD],
            stdin=subprocess.PIPE if request is not None else None,
            text=True,
        )
        if request is not None:
            worker.stdin.write(request + "\n")
            worker.stdin.close()
        deadline = time.monotonic() + 10
        while not pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertTrue(pid_file.is_file(), "Trainer相当の子プロセスが起動しませんでした")
        return worker, pid_file

    def test_cancellation_reclaims_the_trainer_and_its_grandchild(self):
        # キャンセル(SIGINT → KeyboardInterrupt)は、子孫を停止してから作業者を終了させる。
        with tempfile.TemporaryDirectory() as directory:
            worker, pid_file = self.start_worker(directory)
            trainer, grandchild = (int(x) for x in pid_file.read_text().split())
            worker.send_signal(signal.SIGINT)
            worker.wait(timeout=20)
            self.assertNotEqual(worker.returncode, 0)
            self.assertTrue(wait_until_dead(trainer), "キャンセル後にTrainerが残っています")
            self.assertTrue(wait_until_dead(grandchild), "キャンセル後に孫プロセスが残っています")

    def test_abnormal_worker_exit_reclaims_the_trainer(self):
        # 作業者が強制終了(SIGKILL)されても、Trainer相当の子は残らない(Linuxの親死亡シグナルで回収)。
        with tempfile.TemporaryDirectory() as directory:
            worker, pid_file = self.start_worker(directory)
            trainer, grandchild = (int(x) for x in pid_file.read_text().split())
            worker.kill()
            worker.wait(timeout=20)
            self.assertTrue(wait_until_dead(trainer), "作業者の異常終了後にTrainerが残っています")
            # 注意: 孫は Trainer 側の責務であり、作業者の強制終了では回収できない場合がある(既知の制約)。
            if alive(grandchild):
                os.kill(grandchild, signal.SIGKILL)

    # {
    #   責務: [test_sigterm_as_cancellation_reclaims_the_trainer_and_its_grandchild: 停止要求(SIGTERM)を取消として扱う作業者が、Trainerと孫の両方を回収することを確認する]
    # }
    def test_sigterm_as_cancellation_reclaims_the_trainer_and_its_grandchild(self):
        with tempfile.TemporaryDirectory() as directory:
            worker, pid_file = self.start_worker(directory, WORKER_HELPER_SIGTERM_AS_EXIT)
            trainer, grandchild = (int(x) for x in pid_file.read_text().split())
            worker.send_signal(signal.SIGTERM)
            worker.wait(timeout=20)
            self.assertNotEqual(worker.returncode, 0)
            self.assertTrue(wait_until_dead(trainer), "SIGTERM後にTrainerが残っています")
            self.assertTrue(wait_until_dead(grandchild), "SIGTERM後に孫プロセスが残っています")

    # {
    #   責務: [test_default_sigterm_to_worker_main_reclaims_the_trainer_and_its_grandchild: 作業者本体(main)へ既定のSIGTERMを送ったとき、Trainerと孫の両方が残らないことを確認する]
    #   処理: [main を WORKER_ENTRY_PROBE で起動し、stdinの要求で Trainer と孫を起動してから SIGTERM を送る]
    #   補足: [SIGTERM は main の取消ハンドラで SystemExit(143) に変換され、run_reclaiming の回収経路で子孫を停止する]
    # }
    def test_default_sigterm_to_worker_main_reclaims_the_trainer_and_its_grandchild(self):
        request = json.dumps(dict(request_id="sigterm", command="probe", payload={}))
        with tempfile.TemporaryDirectory() as directory:
            worker, pid_file = self.start_worker(directory, WORKER_ENTRY_PROBE, request)
            trainer, grandchild = (int(x) for x in pid_file.read_text().split())
            worker.send_signal(signal.SIGTERM)
            worker.wait(timeout=20)
            self.assertEqual(worker.returncode, 143)
            self.assertTrue(
                wait_until_dead(trainer), "作業者本体のSIGTERM後にTrainerが残っています"
            )
            self.assertTrue(
                wait_until_dead(grandchild), "作業者本体のSIGTERM後に孫プロセスが残っています"
            )

    # {
    #   責務: [test_raw_sigterm_to_worker_reclaims_the_trainer: SIGTERMを処理しない作業者が既定動作で終了したとき、Trainer(直接の子)が親死亡シグナルで回収されることを確認する]
    #   補足: [既知の制約: 既定動作では終了処理が走らないため、孫は回収されない場合がある(作業者のSIGTERM処理が必要)。孫の確認は行わず、残れば後始末する]
    # }
    def test_raw_sigterm_to_worker_reclaims_the_trainer(self):
        with tempfile.TemporaryDirectory() as directory:
            worker, pid_file = self.start_worker(directory)
            trainer, grandchild = (int(x) for x in pid_file.read_text().split())
            worker.send_signal(signal.SIGTERM)
            worker.wait(timeout=20)
            self.assertTrue(wait_until_dead(trainer), "既定のSIGTERM終了後にTrainerが残っています")
            if alive(grandchild):
                os.kill(grandchild, signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
