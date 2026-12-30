"""Pull both private logs over existing SSH. Recover passages from private book JSON."""
from collections import defaultdict
import json
import os
from pathlib import Path
import socket
import subprocess

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent


def fetch_logs():
    ip = socket.gethostbyname('api.sknitterinstance.com')
    command = 'python3 -B /opt/reader-trial/server.py export'
    result = subprocess.run([
        '/usr/bin/ssh', '-CT', '-oBatchMode=yes', '-oStrictHostKeyChecking=yes',
        '-oConnectTimeout=15', '-oClearAllForwardings=yes', '-oForwardAgent=no',
        'root@'+ip, command+' && '+command+' --device computer',
    ], capture_output=True, timeout=90, check=True)
    logs = [json.loads(line) for line in result.stdout.splitlines()]
    if len(logs) != 2 or not all(x['startedAt'] for x in logs):
        raise ValueError('Missing device')
    # The old device snapshots are intentionally never used for live eligibility.
    return [{'rows': log['rows']} for log in logs]


def book_path(book, directory):
    if (not book or book.startswith('.') or '/' in book or '\\' in book or not book.isprintable()
            or book.lower().startswith('jmdict') or book.lower() == 'manifest'):
        return None
    key = book+'.json'
    path = directory / key
    meta = path.with_suffix('.etag')
    config = {**dotenv_values(ROOT / 'ocr_pipeline/.env'), **os.environ}
    client = boto3.client('s3', endpoint_url='https://'+config['R2_ACCOUNT_ID']+'.r2.cloudflarestorage.com',
                          aws_access_key_id=config['R2_ACCESS_KEY_ID'],
                          aws_secret_access_key=config['R2_SECRET_ACCESS_KEY'],
                          region_name='auto', config=Config(connect_timeout=10, read_timeout=30,
                                                           retries={'max_attempts': 1}))
    cond = {'IfNoneMatch': meta.read_text()} if path.is_file() and meta.is_file() else {}
    try:
        response = client.get_object(Bucket=config['R2_BUCKET_NAME'], Key=key, **cond)
    except ClientError as err:
        status = err.response['ResponseMetadata']['HTTPStatusCode']
        if status == 304 and cond:
            return path
        if status == 404:
            return None
        raise
    data = response['Body'].read()
    # A missing or malformed title must not stop other books. Legacy exports
    # may omit filename, as in the reader's parseOcrJson.
    try:
        raw = json.loads(data)
    except (ValueError, UnicodeError):
        return None
    if (not isinstance(raw, dict) or raw.get('filename') not in (None, book)
            or not isinstance(raw.get('pages'), list) or not raw['pages']
            or raw.get('page_count') not in (None, len(raw['pages']))):
        return None
    tmp = path.with_suffix('.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)
    meta.write_text(response['ETag'])
    return path


def attach_passages(events, home, *, resolve=book_path):
    groups = defaultdict(list)
    for e in events:
        groups[e['book']].append(e)
    directory = home / 'books'
    directory.mkdir(mode=0o700, exist_ok=True)
    for book, lookups in groups.items():
        path = resolve(book, directory)
        if not path:
            # An offline reader may have a saved copy while the hosted file
            # is missing or being replaced. Distinguish this from ambiguity.
            for e in lookups:
                e['quality'] = 'unavailable'
            continue
        request = dict(path=str(path), book=book, events=[
            {k: e[k] for k in ('id','page','surface')} for e in lookups])
        result = subprocess.run(['node', str(HERE / 'passages.mjs')], cwd=ROOT,
                                input=json.dumps(request).encode(), capture_output=True,
                                check=True, timeout=120)
        contexts = json.loads(result.stdout)
        for e in lookups:
            e.update(contexts[e['id']])
