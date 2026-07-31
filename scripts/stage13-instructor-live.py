import instructor
from pydantic import BaseModel


class Plan(BaseModel):
    steps: list[str]


client = instructor.from_provider(
    "ollama/qwen2.5-coder:7b-instruct", async_client=False, mode=instructor.Mode.JSON
)
result = client.chat.completions.create(
    response_model=Plan,
    messages=[
        {
            "role": "user",
            "content": (
                'On the first attempt output exactly {"steps":"invalid"}. '
                "If validation feedback is provided, correct steps to a JSON list containing voice verified."
            ),
        }
    ],
    max_retries=1,
    max_tokens=80,
    temperature=0,
)
print("INSTRUCTOR_RESULT=" + result.model_dump_json())
