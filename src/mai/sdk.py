"""Small in-process SDK. Use one Runtime per serial caller."""

from .batch import translate_batch
from .planner import Costs, Planner
from .reports import REPORT_SKILLS
from .studio import Studio


def profit_report(csv_text, *, timeout=10):
    """No file access or models. Return Chinese text and reconciled integer-cent data."""
    costs = Costs()
    try:
        planner = Planner(costs)
        for skill in REPORT_SKILLS:
            planner.register(skill)
        return planner.run(
            ["report", "comparison"],
            {"raw": csv_text},
            allow=planner.skills,
            timeout=timeout,
        )
    finally:
        costs.close()


class Runtime:
    def __init__(
        self,
        *,
        models=False,
        language_helper=None,
        history=None,
        retry_translation=False,
        reuse_translation=False,
        predictive=True,
        balanced=False,
        realtime=False,
        dual_residency=False,
    ):
        self._policy = (
            ("predict_retry" if retry_translation is True else "predict")
            if predictive
            else ("adaptive" if retry_translation is True else "single")
        )
        if predictive and balanced is True:
            self._policy = "balanced_retry" if retry_translation is True else "balanced"
        if dual_residency and not realtime:
            raise ValueError("dual_residency requires realtime")
        if realtime:
            if not predictive or balanced:
                raise ValueError("conflicting routing options")
            self._policy = (
                "realtime"
                + ("_dual" if dual_residency is True else "")
                + ("_retry" if retry_translation is True else "")
            )
        self._reuse = reuse_translation is True
        self._models = models is True
        self._app = Studio(language_helper, history)

    def run(self, goal, text, *, expected="", timeout=60):
        return self._app.execute(
            dict(
                goal=goal,
                text=text,
                expected=expected,
                timeout=timeout,
                models=self._models,
                translation_policy=self._policy,
                reuse_translation=self._reuse,
            )
        )

    def translate_many(self, items, *, timeout=90):
        return translate_batch(
            self._app,
            items,
            models=self._models,
            retry=self._policy == "adaptive" or self._policy.endswith("_retry"),
            timeout=timeout,
        )

    def close(self):
        self._app.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
