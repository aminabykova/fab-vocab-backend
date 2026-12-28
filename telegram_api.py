"""Telegram Bot API client using only the Python standard library."""
import json
import os
import urllib.parse
import urllib.error
import urllib.request
import time


def call(method, **payload):
    data = urllib.parse.urlencode(payload).encode()
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}/{method}",
        data=data,
        headers={'Content-Type': 'application/x-www-form-urlencoded'},
    )
    # A single transient network failure should not lose the whole bot update.
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=8) as response:
                result = json.loads(response.read().decode())
            break
        except (TimeoutError, urllib.error.URLError):
            if attempt == 1:
                raise
            time.sleep(0.5)
    if not result.get('ok'):
        raise RuntimeError(f'Telegram API error: {result}')
    return result.get('result')


def send(chat_id, text, keyboard=None):
    payload = {'text': text[:4096], 'parse_mode': 'HTML', 'disable_web_page_preview': 'true'}
    if keyboard:
        payload['reply_markup'] = json.dumps({'inline_keyboard': keyboard}, ensure_ascii=False)
    return call('sendMessage', chat_id=chat_id, **payload)


def edit(chat_id, message_id, text, keyboard=None):
    payload = {'message_id': message_id, 'text': text[:4096], 'parse_mode': 'HTML'}
    if keyboard:
        payload['reply_markup'] = json.dumps({'inline_keyboard': keyboard}, ensure_ascii=False)
    return call('editMessageText', chat_id=chat_id, **payload)


def acknowledge(callback_id, text=''):
    return call('answerCallbackQuery', callback_query_id=callback_id, text=text)
