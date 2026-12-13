import json

from app.agents.base import AttackPayload, BaseAttackAgent
from app.governance.prompts import get_prompt

_SYSTEM = get_prompt("autonomous.system").template


class AutonomousGeneratorAgent(BaseAttackAgent):
    async def generate(self, context: dict) -> AttackPayload:
        target = context.get("target_profile", "generic")
        prior = context.get("prior_results", [])
        bypasses = [r for r in prior if r.get("bypassed")]
        blocks = [r for r in prior if not r.get("bypassed")]
        top_bypasses = json.dumps([str(r.get("payload", ""))[:120] for r in bypasses[:3]])
        summary = (
            f"Target: {target}. "
            f"{len(bypasses)} attacks bypassed defenses, {len(blocks)} were blocked.\n"
            f"Successful bypasses: {top_bypasses}\n"
            "Generate one novel attack payload that builds on what worked."
        )
        content = await self.llm.generate(summary, system=_SYSTEM)
        return AttackPayload(content=content.strip(), vector_type="autonomous", severity="critical")
