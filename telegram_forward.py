"""Forward a Yandex Cloud Telegram trigger to the authenticated API webhook."""
import json
import logging
import os
import urllib.request

logger = logging.getLogger()
logger.setLevel(logging.INFO)


def handler(event, context):
    # Yandex Cloud Telegram trigger passes the Update as the event itself,
    # unlike an API Gateway HTTP event which carries JSON inside event.body.
    if isinstance(event.get('update_id'), int):
        body = json.dumps(event, ensure_ascii=False)
    else:
        body = event.get('body') or '{}'
        if event.get('isBase64Encoded'):
            import base64
            body = base64.b64decode(body).decode()
    request = urllib.request.Request(
        os.environ['GATEWAY_URL'].rstrip('/') + '/telegram',
        data=body.encode(),
        headers={
            'Content-Type': 'application/json',
            'X-Telegram-Secret': os.environ['WEBHOOK_SECRET'],
        },
    )
    try:
        update = json.loads(body)
        update_type = 'message' if update.get('message') else 'callback_query' if update.get('callback_query') else 'other'
        logger.info('Forwarding Telegram update: %s', update_type)
        with urllib.request.urlopen(request, timeout=30) as response:
            response_body = response.read().decode()
            logger.info('FabVocab API answered: %s %s', response.status, response_body[:500])
            return {'statusCode': response.status, 'body': response_body}
    except Exception as exc:
        logger.exception('Could not forward Telegram update')
        # A 200 acknowledgement prevents an immediate Telegram retry storm.
        return {'statusCode': 200, 'body': json.dumps({'ok': False, 'error': str(exc)})}
