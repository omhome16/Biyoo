import re


def wants_html(prompt: str) -> bool:
    return bool(re.search(r"(?i)(\.html\b|\bhtml\s+(file|game|page|report|artifact|newsletter)\b|\bin\s+html\b)", prompt))


def html_document(text: str) -> str | None:
    if fence := re.fullmatch(r"(?is)\s*```html\s*(.*?)\s*```\s*", text):
        text = fence.group(1)
    if re.match(r"(?is)\s*(?:<!doctype\s+html\s*>\s*)?<html\b", text) and re.search(r"(?is)</html>\s*$", text):
        return text.strip() + "\n"
    return None
