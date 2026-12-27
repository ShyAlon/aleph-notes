import http.client
import json
import ssl

from pydantic import ValidationError

from .engine import ReviewEngine, ReviewProviderError, SYSTEM


class CloudReviewEngine(ReviewEngine):
    def __init__(self, provider, model, key):
        self.provider = provider
        self.model = model
        self._key = key
        self.name, self.host, self.path = {
            'openai': ('OpenAI', 'api.openai.com', '/v1/chat/completions'),
            'deepseek': ('DeepSeek', 'api.deepseek.com', '/chat/completions'),
        }[provider]

    def available(self):
        return bool(self.model and self._key)

    def memory_requirement(self):
        return 0

    def _error(self, status, body):
        try:
            code = json.loads(body)['error'].get('code')
        except (ValueError, KeyError, AttributeError, TypeError):
            code = None
        if status == 401:
            reason = 'The API key was rejected. Create a valid API key in your provider dashboard and paste it into Settings.'
        elif status == 403:
            reason = 'Access was denied. Check the key’s project permissions, model access, and supported region.'
        elif status == 402 or code in ('insufficient_quota', 'billing_hard_limit_reached'):
            reason = 'Your API balance or quota is exhausted. Check billing and add funds or raise the spending limit.'
        elif status == 404 or code == 'model_not_found':
            reason = 'The model is unavailable for this key. Check the exact model ID and your project’s model access.'
        elif status == 429:
            reason = 'The API rate limit was reached. Wait briefly and retry, or check your project limits.'
        elif status >= 500:
            reason = 'The provider is temporarily unavailable. Retry in a moment and check its status page if the issue persists.'
        elif status in (400, 422):
            reason = 'The provider rejected the request. Check the model ID and choose a model that supports chat and JSON output.'
        else:
            reason = 'Check your provider dashboard and retry.'
        return ReviewProviderError(f'{self.name} returned HTTP {status}. {reason}')

    def _complete(self, messages, *, limit, timeout, json_output=False):
        if not self.available():
            raise ReviewProviderError(f'Enter a model ID and an API key for {self.name} in Settings.')
        if not self._key.isascii() or any(c.isspace() or not c.isprintable() for c in self._key):
            raise ReviewProviderError(f'The {self.name} API key contains invalid characters. Copy it again from the provider dashboard.')
        payload = dict(model=self.model, messages=messages, stream=False)
        if self.provider == 'deepseek':
            payload.update(max_tokens=limit, thinking={'type': 'disabled'})
        else:
            payload.update(max_completion_tokens=limit, store=False)
        if json_output:
            payload['response_format'] = {'type': 'json_object'}
        connection = http.client.HTTPSConnection(self.host, timeout=timeout)
        try:
            connection.request('POST', self.path, body=json.dumps(payload).encode(), headers={
                'Authorization': f'Bearer {self._key}', 'Content-Type': 'application/json',
            })
            response = connection.getresponse()
            body = response.read(2_000_001)
            if response.status != 200:
                raise self._error(response.status, body)
            if len(body) > 2_000_000:
                raise ReviewProviderError(f'{self.name} returned a response that was too large. Try another model.')
            choice = json.loads(body)['choices'][0]
            content = choice['message']['content']
            if choice.get('finish_reason') == 'length' or not isinstance(content, str) or not content.strip():
                raise ReviewProviderError(f'{self.name} returned no complete text. Try another chat model.')
            return content
        except TimeoutError as exc:
            raise ReviewProviderError(f'{self.name} timed out. Check your connection, then retry.') from exc
        except ssl.SSLError as exc:
            raise ReviewProviderError(f'Could not establish a secure connection to {self.name}. Check your network and system clock.') from exc
        except (OSError, http.client.HTTPException) as exc:
            raise ReviewProviderError(f'Could not reach {self.name}. Check your internet connection, firewall, or VPN and retry.') from exc
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            raise ReviewProviderError(f'{self.name} returned an unexpected response. Retry or choose another chat model.') from exc
        finally:
            connection.close()

    def test(self):
        self._complete([{'role': 'user', 'content': 'Reply with Hello world.'}], limit=256, timeout=35)

    def generate(self, schema, instruction, data):
        messages = [
            {'role': 'system', 'content': SYSTEM + '\nJSON schema:\n' + json.dumps(schema.model_json_schema())},
            {'role': 'user', 'content': instruction + '\nDATA:\n' + json.dumps(data, ensure_ascii=False)},
        ]
        content = self._complete(messages, limit=4096, timeout=120, json_output=True)
        try:
            return schema.model_validate_json(content).model_dump()
        except ValidationError as exc:
            raise ReviewProviderError(f'{self.name} did not return valid review data. Try another model with JSON output support.') from exc
