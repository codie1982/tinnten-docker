from unittest import TestCase
from unittest.mock import patch
import capacity
import lab
import replay


class RehearsalTests(TestCase):
    def test_disjoint_names_and_accounts(self):
        a, b = lab.Rehearsal(), lab.Rehearsal()
        self.assertEqual(len({lab.NET, lab.network_for(a), lab.network_for(b)}), 3)
        self.assertNotEqual(a["api"], b["api"])
        for key in lab.MEMORY:
            self.assertEqual(len({lab.name_for(key), lab.name_for(key, a), lab.name_for(key, b)}), 3)

    def test_no_restart_or_removal_of_real_or_data_services(self):
        state = lab.Rehearsal()
        state.created["mongo"] = "id"
        with patch.object(replay, "call") as docker:
            for s, key in [({}, "api"), (state, "mongo"), (state, "api")]:
                with self.assertRaises(lab.Mismatch):
                    replay.restart(s, key)
            for s in [{}, state]:
                with self.assertRaises(lab.Mismatch):
                    replay.remove(s, "mongo", "foreign")
            docker.assert_not_called()

    def test_identity_mismatch_before_restart(self):
        s = lab.Rehearsal()
        s.created["api"] = "known"
        with patch.object(replay, "verify_network"), patch.object(replay, "call") as docker, \
                patch.object(replay, "verify_container", return_value={"Id":"unexpected"}):
            with self.assertRaises(lab.Mismatch):
                replay.restart(s, "api")
            docker.assert_not_called()

    def test_host_counters(self):
        a = dict(t=1, ticks=100, idle=40, wait=5, pages_in=0, pages_out=1)
        b = dict(t=2, ticks=200, idle=90, wait=8, pages_in=256, pages_out=1,
                 available=7*2**20, swap=2**20, free=10*2**30)
        with patch("os.sysconf", return_value=4096):
            summary = capacity.summarize(a, b)
        self.assertEqual(summary["busy_pct"], 47)
        self.assertEqual(summary["iowait_pct"], 3)
        self.assertEqual(summary["swap_in_mib"], 1)
        self.assertEqual(summary["swap_out_mib"], 0)
        capacity.headroom(b)
        with self.assertRaises(lab.Mismatch):
            capacity.headroom(b, 12)
        with self.assertRaises(lab.Mismatch):
            capacity.headroom({**b, "free": 0})

    def test_abnormal_stop_blocks_restart(self):
        for code, oom in [(137, False), (1, False), (0, True)]:
            with self.assertRaises(lab.Mismatch):
                replay.confirm_stop(dict(Status="exited", ExitCode=code, OOMKilled=oom))
        for code in (0, 143):
            replay.confirm_stop(dict(Status="exited", ExitCode=code, OOMKilled=False))

    def test_research_disabled_only_for_disposable_stack(self):
        import api
        s = lab.Rehearsal()
        self.assertNotIn("RESEARCH_ASYNC_EXECUTION_ENABLED", api.settings(dict(s)))
        for env in [api.settings(s), replay.chat.worker_settings(s, "conversation-v20-turn-worker")]:
            self.assertEqual(env["RESEARCH_ASYNC_EXECUTION_ENABLED"], "false")
            self.assertEqual(env["RESEARCH_EXECUTION_RECOVERY_ENABLED"], "false")
