import os
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

TMP = tempfile.TemporaryDirectory()
os.environ["ISL_DATA"] = TMP.name
os.environ["ISL_TOKEN"] = "test-token"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class StudioAPITests(unittest.TestCase):
    def setUp(self):
        self.headers = {"x-token": "test-token"}

    def test_participant_consent_session_and_scheduler(self):
        with TestClient(server.APP) as c:
            # 1. Register participant S001
            r = c.post(
                "/api/studio/participants",
                json={
                    "participant_id": "S001",
                    "age_range": "20-25",
                    "handedness": "right",
                    "split_assignment": "train",
                },
                headers=self.headers,
            )
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["consent_status"], "pending")

            # 2. Session creation must fail without consent
            r_fail = c.post(
                "/api/studio/sessions",
                json={"participant_id": "S001", "mode": "supervised"},
                headers=self.headers,
            )
            self.assertEqual(r_fail.status_code, 409)

            # 3. Grant consent
            r_con = c.post(
                "/api/studio/participants/S001/consent",
                json={"consent_status": "granted", "operator": "student1"},
                headers=self.headers,
            )
            self.assertEqual(r_con.status_code, 200)
            self.assertEqual(r_con.json()["consent_status"], "granted")

            # 4. Create session
            r_ses = c.post(
                "/api/studio/sessions",
                json={"participant_id": "S001", "mode": "autonomous", "operator": "student1"},
                headers=self.headers,
            )
            self.assertEqual(r_ses.status_code, 200, r_ses.text)
            sid = r_ses.json()["session_id"]

            # 5. Generate schedule
            r_sch = c.post(
                "/api/studio/scheduler/generate",
                json={
                    "participant_ids": ["S001"],
                    "repetitions": 2,
                    "conditions": ["normal"],
                    "max_words": 5,
                    "sentences_per_participant": 2,
                },
                headers=self.headers,
            )
            self.assertEqual(r_sch.status_code, 200, r_sch.text)
            self.assertGreater(r_sch.json()["inserted"], 0)

            # 6. Re-generating same schedule must not duplicate tasks
            r_sch2 = c.post(
                "/api/studio/scheduler/generate",
                json={
                    "participant_ids": ["S001"],
                    "repetitions": 2,
                    "conditions": ["normal"],
                    "max_words": 5,
                    "sentences_per_participant": 2,
                },
                headers=self.headers,
            )
            self.assertEqual(r_sch2.status_code, 200)
            self.assertEqual(r_sch2.json()["inserted"], 0)

            # 7. Calibration create & validate
            r_cal = c.post(
                "/api/studio/calibrations",
                json={"operator": "student1", "signing_volume_notes": "2m x 2m"},
                headers=self.headers,
            )
            self.assertEqual(r_cal.status_code, 200)
            cid = r_cal.json()["calibration_id"]
            r_cal_val = c.post(
                f"/api/studio/calibrations/{cid}/validate",
                json={"valid": True, "quality_status": "verified"},
                headers=self.headers,
            )
            self.assertEqual(r_cal_val.status_code, 200)
            self.assertEqual(r_cal_val.json()["valid"], 1)

            # 8. Pause & complete session
            r_pause = c.post(
                f"/api/studio/sessions/{sid}/control",
                json={"status": "paused"},
                headers=self.headers,
            )
            self.assertEqual(r_pause.status_code, 200)
            self.assertEqual(r_pause.json()["status"], "paused")

            # 9. Analytics, Dataset Card, Export, Audit
            self.assertEqual(c.get("/api/studio/analytics", headers=self.headers).status_code, 200)
            self.assertEqual(c.get("/api/studio/dataset-card", headers=self.headers).status_code, 200)
            self.assertEqual(c.get("/api/studio/export?format=csv", headers=self.headers).status_code, 200)
            audit = c.get("/api/studio/audit", headers=self.headers)
            self.assertEqual(audit.status_code, 200)
            self.assertGreater(len(audit.json()["items"]), 0)


if __name__ == "__main__":
    unittest.main()
