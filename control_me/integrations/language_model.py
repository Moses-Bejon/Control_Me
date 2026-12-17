"""Hosted and local language-model API client."""

from __future__ import annotations

import base64
import mimetypes
from pathlib import Path
from typing import Any


class LanguageModel:
    def describe_image(
        self,
        image_path: str,
        api_key: str | None,
        model_id: str,
        prompt: str,
        use_local_model: bool,
    ) -> str:
        if use_local_model:
            from ollama import chat

            response = chat(
                model=model_id,
                messages=[{"role": "user", "content": prompt, "images": [image_path]}],
            )
            return response["message"]["content"]

        from litellm import completion

        image = Path(image_path).read_bytes()
        image_b64 = base64.b64encode(image).decode("utf-8")
        mime_type = mimetypes.guess_type(image_path)[0] or "image/png"
        response = completion(
            model=model_id,
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime_type};base64,{image_b64}"},
                        },
                    ],
                }
            ],
            api_key=api_key,
        )
        return response.choices[0].message.content

    def generate_text(
        self,
        messages: list[dict[str, Any]],
        api_key: str | None,
        model_id: str,
        use_local_model: bool,
    ) -> str:
        if use_local_model:
            from ollama import chat

            response = chat(model=model_id, messages=messages)
            return response["message"]["content"]

        from litellm import completion

        response = completion(model=model_id, messages=messages, api_key=api_key or None)
        return response.choices[0].message.content

    def summarize_text(
        self,
        observations: str,
        api_key: str | None,
        model_id: str,
        use_local_model: bool,
        prompt: str,
    ) -> str:
        message = f"{prompt}\n\nHourly observations:\n{observations}"
        return self.generate_text(
            [{"role": "user", "content": message}],
            api_key,
            model_id,
            use_local_model,
        )
