"""OpenAI-compatible function calling with explicit request and token budgets."""

import json
import os
from dataclasses import dataclass


class ModelUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ModelReply:
    calls: list[ToolCall]
    tokens: int
    message: dict
    input_tokens: int = 0
    output_tokens: int = 0


def configured_model() -> str:
    return os.getenv('PATCHPROOF_MODEL', 'gpt-4.1-mini')


def model_configured() -> bool:
    return bool(os.getenv('OPENAI_API_KEY') or os.getenv('OPENAI_BASE_URL'))


class OpenAIModel:
    def __init__(self):
        if not model_configured():
            raise ModelUnavailable('Set OPENAI_API_KEY (or OPENAI_BASE_URL for a local model) to enable autonomous repair')
        try:
            from openai import OpenAI
        except ImportError as error:
            raise ModelUnavailable('Install the agent requirements before starting autonomous repair') from error
        self.name = configured_model()
        self.client = OpenAI(api_key=os.getenv('OPENAI_API_KEY') or 'local', max_retries=0)

    def complete(self, messages, tools, *, max_tokens, timeout) -> ModelReply:
        try:
            response = self.client.chat.completions.create(
                model=self.name, messages=messages, tools=tools, tool_choice='required',
                parallel_tool_calls=False, max_completion_tokens=min(max_tokens, 3000), timeout=timeout,
            )
        except Exception as error:
            raise ModelUnavailable(f'Model request failed ({type(error).__name__})') from error
        if not response.choices:
            raise ModelUnavailable('Model response had no choices')
        message = response.choices[0].message
        calls = []
        for item in message.tool_calls or []:
            if item.type != 'function':
                continue
            try:
                arguments = json.loads(item.function.arguments)
            except json.JSONDecodeError:
                arguments = {'invalid_arguments': True}
            calls.append(ToolCall(item.id, item.function.name, arguments))
        usage = response.usage
        if usage is None:
            raise ModelUnavailable('Model response omitted token usage; budget cannot be verified')
        assistant_message = {'role': 'assistant', 'content': message.content,
                             'tool_calls': [call.model_dump(exclude_none=True) for call in message.tool_calls or []]}
        return ModelReply(calls, usage.total_tokens, assistant_message, usage.prompt_tokens, usage.completion_tokens)
