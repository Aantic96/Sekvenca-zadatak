"""A stand-in for recept.claude.ask that behaves like it: rule checks get one retry."""

from recept.claude import ClaudeError


class FakeAsk:
    def __init__(self, *answers, fail_on=()):
        self.answers, self.fail_on = list(answers), set(fail_on)
        self.calls, self.prompts, self.images, self.steps = 0, [], [], []

    @property
    def prompt(self) -> str:
        return self.prompts[-1]

    def __call__(self, prompt, images, schema, *, step, project=None, config=None, check=None):
        self.calls += 1
        self.prompts.append(prompt)
        self.images.append(list(images))
        self.steps.append(step)
        if step in self.fail_on:
            raise ClaudeError("limit")
        problem = ""
        for _ in (1, 2):
            answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            answer = answer(step) if callable(answer) else answer
            value = schema.model_validate(answer.model_dump(mode="json"))
            try:
                if check:
                    check(value)
                return value
            except ValueError as error:
                problem = str(error)
        raise ClaudeError("invalid_output", problem)
