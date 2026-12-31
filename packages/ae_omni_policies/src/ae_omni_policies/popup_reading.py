"""Pop-up needs reading: refuse a Claude question pop-up with nothing to read.

A pop-up that holds only a question leaves the user nothing to decide from. This policy
denies an ``AskUserQuestion`` call when none of its questions carries a reading (the text
above the last ``Question:`` line), and tells the model how to write one. It is off until
added on Settings > Global Policies (2026-12).

It reads only the call's own arguments, never the transcript: the removed pop-up text
guard did, ran before the text was written, and refused a legitimate pop-up on
2026-11-09. Anything missing or malformed abstains.
"""

from __future__ import annotations

from omnigent.policies.schema import PolicyCallable, PolicyEvent, PolicyResponse

from ae_omni_policies.question_shape import split_reading

# The example sits on real lines of its own: an agent that copied a written-out backslash-n
# would send a question with no marker line and be denied again every time.
REASON = (
    "This pop-up was stopped because it has nothing for the user to read. Put what they "
    "need to decide above the question, in the same question text, and put the question "
    'on its own last line, starting with "Question:". Above that line, put only what '
    "applies to every choice: a summary of what is being decided first, then shared "
    "context, a comparison table or an error. Put what each choice does in that choice's "
    "description: one short summary line, not wrapped, that names any effect that cannot "
    "be undone, then a line break, then the details (lists, tables and code render). Do "
    "not repeat a choice's details in the reading, and do not leave the reading empty. "
    "For example:\n"
    "Two fixes for the failing import are ready, and both change the same file.\n"
    "Question: Which should I apply?\n"
    "Then ask again."
)


def _has_reading(text: str) -> bool:
    return bool(split_reading(text)[0].strip())


def popup_needs_reading() -> PolicyCallable:
    """Factory: deny an ``AskUserQuestion`` call whose questions carry nothing to read.

    :returns: The policy callable.
    """

    def evaluate(event: PolicyEvent) -> PolicyResponse | None:
        if event.get("type") != "tool_call" or event.get("target") != "AskUserQuestion":
            return None
        data = event.get("data")
        arguments = data.get("arguments") if isinstance(data, dict) else None
        questions = arguments.get("questions") if isinstance(arguments, dict) else None
        if not isinstance(questions, list) or not questions:
            return None
        texts = [e.get("question") if isinstance(e, dict) else None for e in questions]
        # Any entry without a string question is a malformed call: Claude Code's schema
        # check rejects it, so abstain.
        if not all(isinstance(text, str) for text in texts):
            return None
        # One reading anywhere passes: the form shows the first question's on later ones.
        if any(_has_reading(text) for text in texts):
            return None
        return {"result": "DENY", "reason": REASON}

    return evaluate
