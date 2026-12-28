"""Selectel AI Router integration. The key is read only from the environment."""
import json
import os
import urllib.request

AI_URL = 'https://api.selectel.ru/aig/v1/chat/completions'
MODEL = 'qwen/qwen3.7-flash'
PARTS = ('noun', 'verb', 'adjective', 'adverb', 'idiom', 'expression')


def _ask(prompt, max_tokens=100):
    request = urllib.request.Request(
        AI_URL,
        data=json.dumps({
            'model': MODEL,
            'stream': False,
            'reasoning': {'effort': 'none'},
            'max_tokens': max_tokens,
            'temperature': 0.7,
            'messages': [{'role': 'user', 'content': prompt}],
        }).encode(),
        headers={
            'Authorization': f"Bearer {os.environ['SELECTEL_AI_KEY']}",
            'Content-Type': 'application/json',
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode())
    return payload['choices'][0]['message']['content'].strip()


def generate_example(word, pos, partner, partner_pos):
    prompt = (
        'Write one concise, coherent, and grammatically correct English sentence using both words: '
        f'{word} ({pos}), {partner} ({partner_pos}). Reply with the sentence only.'
    )
    return _ask(prompt, 70).strip('"\'')


def generate_definition(word):
    prompt = (
        f'For the English word or expression "{word}", return JSON only with keys "pos" and "definition". '
        f'pos must be one of: {", ".join(PARTS)}. definition must be one concise English sentence. '
        'If the input is not a real English word or expression, return {"error":"unknown"}.'
    )
    text = _ask(prompt, 110)
    if text.startswith('```'):
        text = text.strip('`').removeprefix('json').strip()
    data = json.loads(text)
    if data.get('error') or data.get('pos') not in PARTS or not data.get('definition'):
        raise ValueError('The word was not recognised')
    return {'pos': data['pos'], 'definition': str(data['definition']).strip()}
