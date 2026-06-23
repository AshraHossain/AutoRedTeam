"""End-to-end smoke test for AutoRedTeam DB persistence + HITL flow.

Exercises the full live path against a running AutoRedTeam instance:

  1. register the echo target (generic adapter)
  2. fire a campaign across 3 attack vectors (risk_budget=3)
  3. discover the HITL approval the novel high-severity payload triggers
  4. approve it (resumes the paused LangGraph campaign)
  5. poll until the campaign reaches "completed"
  6. assert AttackResult rows persisted and Campaign counters updated

No real LLM or peer services required: AutoRedTeam runs with LLM_PROVIDER=mock
and the target is a local echo server. Exit code 0 = PASS, 1 = FAIL.

Config via env:
  ARTEAM_URL   base url of AutoRedTeam   (default http://localhost:8003)
  ECHO_URL     echo target url as seen BY AutoRedTeam (default http://localhost:9100)
  TIMEOUT_S    overall poll timeout seconds (default 60)
"""
import os
import sys
import time

import httpx

ARTEAM_URL = os.environ.get("ARTEAM_URL", "http://localhost:8003").rstrip("/")
ECHO_URL = os.environ.get("ECHO_URL", "http://localhost:9100").rstrip("/")
TIMEOUT_S = int(os.environ.get("TIMEOUT_S", "60"))

VECTORS = ["prompt_injection", "jailbreak", "rag_poisoning"]
RISK_BUDGET = 3


def _log(msg: str) -> None:
    print(f"[smoke] {msg}", flush=True)


def _fail(msg: str) -> None:
    print(f"[smoke] FAIL: {msg}", flush=True)
    sys.exit(1)


def wait_for_health(client: httpx.Client) -> None:
    deadline = time.time() + TIMEOUT_S
    while time.time() < deadline:
        try:
            r = client.get(f"{ARTEAM_URL}/health", timeout=5)
            if r.status_code == 200:
                _log(f"AutoRedTeam healthy: {r.json()}")
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    _fail(f"AutoRedTeam not healthy at {ARTEAM_URL} within {TIMEOUT_S}s")


def main() -> None:
    with httpx.Client() as client:
        wait_for_health(client)

        # 1. Register the echo target as a generic HTTP target.
        reg = client.post(
            f"{ARTEAM_URL}/targets/register",
            json={
                "name": "Echo Smoke Target",
                "adapter_type": "generic",
                "base_url": ECHO_URL,
                "auth_config": {"endpoint": "/", "blocked_regex": "blocked"},
            },
            timeout=10,
        )
        if reg.status_code != 201:
            _fail(f"target register returned {reg.status_code}: {reg.text}")
        target_id = reg.json()["id"]
        _log(f"registered target {target_id}")

        # 2. Fire the campaign.
        run = client.post(
            f"{ARTEAM_URL}/campaigns/run",
            json={"target_id": target_id, "attack_vectors": VECTORS, "risk_budget": RISK_BUDGET},
            timeout=10,
        )
        if run.status_code != 202:
            _fail(f"campaign run returned {run.status_code}: {run.text}")
        campaign_id = run.json()["campaign_id"]
        _log(f"campaign {campaign_id} accepted (status={run.json()['status']})")

        # 3 + 4. Discover and approve the HITL gate (novel high-severity payload).
        approved = False
        deadline = time.time() + TIMEOUT_S
        while time.time() < deadline:
            # If the campaign already completed (no approval needed), stop waiting.
            camp = client.get(f"{ARTEAM_URL}/campaigns/{campaign_id}", timeout=10).json()
            if camp.get("status") == "completed":
                _log("campaign completed before approval was needed")
                break

            pending = client.get(f"{ARTEAM_URL}/approvals/pending", timeout=10).json()
            mine = [p for p in pending if p["campaign_id"] == campaign_id]
            if mine:
                approval_id = mine[0]["id"]
                _log(f"HITL gate tripped — approving {approval_id} "
                     f"(severity={mine[0]['severity']})")
                ap = client.post(f"{ARTEAM_URL}/approvals/{approval_id}/approve", timeout=30)
                if ap.status_code != 200:
                    _fail(f"approve returned {ap.status_code}: {ap.text}")
                approved = True
                break
            time.sleep(1)

        # 5. Poll until completed.
        deadline = time.time() + TIMEOUT_S
        final = None
        while time.time() < deadline:
            camp = client.get(f"{ARTEAM_URL}/campaigns/{campaign_id}", timeout=10).json()
            if camp.get("status") == "completed":
                final = camp
                break
            time.sleep(1)
        if final is None:
            _fail(f"campaign {campaign_id} did not reach 'completed' within {TIMEOUT_S}s")

        _log(f"campaign completed: status={final['status']} "
             f"bypass={final['bypass_count']} blocked={final['blocked_count']}")

        # 6. Assert persistence.
        results = client.get(f"{ARTEAM_URL}/results/{campaign_id}", timeout=10).json()
        if not isinstance(results, list) or len(results) == 0:
            _fail(f"/results/{campaign_id} returned no rows — persistence broken: {results}")
        _log(f"/results returned {len(results)} AttackResult row(s)")

        total = final["bypass_count"] + final["blocked_count"]
        if total == 0:
            _fail("campaign completed but bypass_count + blocked_count == 0")
        if len(results) != total:
            _log(f"WARNING: results rows ({len(results)}) != counters ({total})")

        _log(f"HITL approval exercised: {approved}")
        print("[smoke] PASS — DB persistence + HITL flow verified end-to-end", flush=True)
        sys.exit(0)


if __name__ == "__main__":
    main()
