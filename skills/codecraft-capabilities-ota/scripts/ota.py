#!/usr/bin/env python3
"""CodeCraft OTA owner client: manage your own community firmware products, releases,
rollout lists and upgrade events. Standard library only; no automatic retries."""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Keep the installed skill directory free of Python bytecode caches.
sys.dont_write_bytecode = True

BASE = '/deviceapi/ota-services/v1'
MAX_FIRMWARE = 16 * 1024 * 1024
MAX_RESPONSE = 4 * 1024 * 1024
PRODUCT_KEY = re.compile(r'^[a-z0-9][a-z0-9._-]{1,63}$')
BOARD_FAMILY = re.compile(r'^[A-Za-z0-9._-]{1,64}$')
VERSION = re.compile(r'^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$')
EUI = re.compile(r'^[0-9A-Fa-f]{16}$')
EVENTS = ('check', 'download_ok', 'download_fail', 'apply_ok', 'apply_fail')


class SkillError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def product_key(value):
    if not PRODUCT_KEY.match(value):
        raise SkillError('Product key must be 2-64 characters of lowercase letters, digits, ".", "_" or "-", starting with a letter or digit.')
    return value


def release_id(value):
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError):
        raise SkillError('Release ID must be a UUID.') from None


def eui_list(values):
    result = []
    for value in values:
        if not EUI.match(value):
            raise SkillError('Each EUI must be 16 hexadecimal characters.')
        eui = value.upper()
        if eui not in result:
            result.append(eui)
    if not 1 <= len(result) <= 500:
        raise SkillError('Provide 1-500 distinct EUIs.')
    return result


def read_limited(path, maximum):
    with open(Path(path).expanduser(), 'rb') as source:
        data = source.read(maximum + 1)
    if not data or len(data) > maximum:
        raise SkillError(f'Input must contain 1..{maximum} bytes.')
    return data


def multipart(fields, filename, data):
    boundary = 'codecraft-' + uuid.uuid4().hex
    parts = []
    for key, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode())
    parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                  'Content-Type: application/octet-stream\r\n\r\n').encode())
    parts.extend([data, f'\r\n--{boundary}--\r\n'.encode()])
    return b''.join(parts), 'multipart/form-data; boundary=' + boundary


class OTAAPI:
    def __init__(self):
        origin = os.environ.get('CODECRAFT_API_ORIGIN', '')
        parsed = urllib.parse.urlsplit(origin)
        local_http = parsed.scheme == 'http' and parsed.hostname in ('localhost', '127.0.0.1', '::1')
        if (not parsed.hostname or (parsed.scheme != 'https' and not local_http)
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in ('', '/')):
            raise SkillError('CODECRAFT_API_ORIGIN must be an HTTPS origin without path/credentials/query; HTTP is allowed only on loopback.')
        token_file = os.environ.get('CODECRAFT_ACCESS_TOKEN_FILE')
        if not token_file:
            raise SkillError('Set CODECRAFT_ACCESS_TOKEN_FILE to a private file containing your CodeCraft account access token.')
        token = read_limited(token_file, 8192).decode('utf-8', 'replace').strip()
        if not token or re.search(r'[\s\x00-\x1f\x7f]', token):
            raise SkillError('The access token file must contain exactly one token without whitespace.')
        self.origin = origin.rstrip('/')
        self.authorization = 'Bearer ' + token
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def call(self, method, path, query=None, body=None, raw=None, content_type=None):
        if not path.startswith(BASE + '/') or '?' in path or '#' in path or '\\' in path:
            raise SkillError('Only fixed CodeCraft OTA API paths are accepted.')
        url = self.origin + path
        if query:
            url += '?' + urllib.parse.urlencode({k: v for k, v in query.items() if v not in (None, '')})
        headers = {'Authorization': self.authorization, 'Accept': 'application/json'}
        data = raw
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
            content_type = 'application/json'
        if data is not None:
            headers['Content-Type'] = content_type
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self.opener.open(request, timeout=120) as response:
                payload = response.read(MAX_RESPONSE + 1)
        except urllib.error.HTTPError as error:
            raise SkillError(self.failure(error)) from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            raise SkillError('Network failure; the request outcome is uncertain. Query the current state before repeating a write. No automatic retry.') from None
        if len(payload) > MAX_RESPONSE:
            raise SkillError('API response exceeds the local size limit; no automatic retry.')
        try:
            envelope = json.loads(payload)
        except (ValueError, UnicodeError):
            raise SkillError('API returned invalid JSON; no automatic retry.') from None
        if not isinstance(envelope, dict) or envelope.get('code') != 200:
            raise SkillError('API reported a failure; no automatic retry.')
        return envelope.get('data')

    @staticmethod
    def failure(error):
        status = error.code
        text = ''
        try:
            envelope = json.loads(error.read(65536))
            if isinstance(envelope, dict):
                message = envelope.get('msg')
                detail = envelope.get('detail')
                text = message if isinstance(message, str) else ''
                if isinstance(detail, str) and detail:
                    text = (text + ': ' if text else '') + detail
        except (ValueError, UnicodeError, OSError, http.client.HTTPException):
            pass
        finally:
            error.close()
        hints = {401: 'The access token is missing, invalid or expired.', 403: 'This operation is not allowed for your account or resource.',
                 404: 'The product or release was not found.', 409: 'The resource state does not allow this operation.',
                 413: 'The firmware exceeds the size limit.', 422: 'The request parameters are invalid.',
                 429: 'The daily upload limit is exhausted.', 503: 'The service is temporarily unavailable.'}
        return f'HTTP {status}: {(text or hints.get(status, "Request failed."))[:300]} No automatic retry.'


def emit(data):
    print(json.dumps(data, ensure_ascii=False, indent=2))


def confirm(args, action):
    if not args.confirm:
        raise SkillError(f'{action} affects devices or deletes data; obtain the user\'s explicit approval and add --confirm.')


def paging(args):
    if args.limit is not None and not 1 <= args.limit <= 100:
        raise SkillError('--limit must be 1-100.')
    return {'limit': args.limit, 'cursor': args.cursor}


def version_tuple(value):
    return tuple(int(part) for part in value.split('.'))


def highest_version(api, key):
    """Highest version among all releases (any status) of a product, or None."""
    best = None
    cursor = None
    for _ in range(100):  # hard page bound: 100 pages x 100 releases
        page = api.call('GET', BASE + '/products/' + key + '/releases', {'limit': 100, 'cursor': cursor})
        for item in page.get('items') or []:
            version = item.get('version')
            if isinstance(version, str) and VERSION.match(version) and (best is None or version_tuple(version) > version_tuple(best)):
                best = version
        cursor = page.get('next_cursor')
        if not cursor:
            return best
    raise SkillError('Release history is too long to scan; list releases manually and choose the version.')


def bump(version, part):
    major, minor, patch = version_tuple(version)
    return {'major': f'{major + 1}.0.0', 'minor': f'{major}.{minor + 1}.0', 'patch': f'{major}.{minor}.{patch + 1}'}[part]


def products(api, args):
    if args.action == 'list':
        emit(api.call('GET', BASE + '/products', {'scope': 'community', **paging(args)}))
    elif args.action == 'create':
        body = {'product_key': product_key(args.key), 'scope': 'community', 'name': args.name.strip()}
        if args.board_family:
            if not BOARD_FAMILY.match(args.board_family):
                raise SkillError('Board family allows letters, digits, ".", "_" and "-", at most 64 characters.')
            body['board_family'] = args.board_family
        if not 1 <= len(body['name']) <= 128 or '\n' in body['name'] or '\r' in body['name']:
            raise SkillError('Name must be 1-128 characters on one line.')
        emit(api.call('POST', BASE + '/products', body=body))
    elif args.action == 'update':
        body = {}
        if args.name is not None:
            body['name'] = args.name.strip()
        if args.board_family is not None:
            if args.board_family and not BOARD_FAMILY.match(args.board_family):
                raise SkillError('Board family allows letters, digits, ".", "_" and "-", at most 64 characters.')
            body['board_family'] = args.board_family
        if args.status is not None:
            confirm(args, 'Changing product status')
            body['status'] = args.status
        if not body:
            raise SkillError('Provide at least one of --name, --board-family or --status.')
        emit(api.call('PATCH', BASE + '/products/' + product_key(args.key), body=body))
    else:
        confirm(args, 'Deleting a product')
        emit(api.call('DELETE', BASE + '/products/' + product_key(args.key)))


def releases(api, args):
    if args.action == 'list':
        emit(api.call('GET', BASE + '/products/' + product_key(args.product_key) + '/releases',
                      {'status': args.status, **paging(args)}))
    elif args.action == 'next-version':
        key = product_key(args.product_key)
        current = highest_version(api, key)
        emit({'highest_version': current, 'next_version': bump(current, args.bump) if current else '1.0.0'})
    elif args.action == 'upload':
        if not VERSION.match(args.version):
            raise SkillError('Version must be MAJOR.MINOR.PATCH.')
        if args.min_compatible_version and not VERSION.match(args.min_compatible_version):
            raise SkillError('Minimum compatible version must be MAJOR.MINOR.PATCH.')
        firmware = read_limited(args.file, MAX_FIRMWARE)
        # Devices only update to higher versions, so a non-increasing upload would never reach them.
        current = highest_version(api, product_key(args.product_key))
        if current and version_tuple(args.version) <= version_tuple(current) and not args.allow_lower_version:
            raise SkillError(f'Version {args.version} is not higher than existing {current}; devices would never receive it. '
                             'Use "releases next-version" or pass --allow-lower-version for a deliberate backport.')
        fields = {'version': args.version, 'sha256': hashlib.sha256(firmware).hexdigest()}
        if args.notes:
            fields['notes'] = args.notes
        if args.min_compatible_version:
            fields['min_compatible_version'] = args.min_compatible_version
        if args.mandatory:
            fields['mandatory'] = 'true'
        body, content_type = multipart(fields, 'firmware.bin', firmware)
        emit(api.call('POST', BASE + '/products/' + product_key(args.product_key) + '/releases', raw=body, content_type=content_type))
    else:
        rid = release_id(args.release_id)
        if args.action == 'delete':
            confirm(args, 'Deleting a draft release')
            emit(api.call('DELETE', BASE + '/releases/' + rid))
        else:
            confirm(args, args.action.capitalize() + ' of a release')
            emit(api.call('POST', BASE + '/releases/' + rid + '/' + args.action))


def rollout(api, args):
    rid = release_id(args.release_id)
    if args.action == 'get':
        emit(api.call('GET', BASE + '/releases/' + rid + '/rollout'))
    elif args.action == 'set':
        confirm(args, 'Changing rollout')
        body = {'mode': args.mode}
        if args.mode == 'percent':
            if args.percent is None or not 0 <= args.percent <= 100:
                raise SkillError('--percent 0-100 is required for percent mode.')
            body['percent'] = args.percent
        elif args.percent is not None:
            raise SkillError('--percent is only valid with --mode percent.')
        emit(api.call('PUT', BASE + '/releases/' + rid + '/rollout', body=body))
    elif args.action == 'devices-list':
        emit(api.call('GET', BASE + '/releases/' + rid + '/rollout/euis', {'kind': args.kind, **paging(args)}))
    else:
        euis = list(args.eui or [])
        if args.eui_file:
            euis += read_limited(args.eui_file, 64 * 1024).decode('utf-8').split()
        euis = eui_list(euis)
        confirm(args, 'Changing the rollout device list')
        if args.action == 'devices-add':
            emit(api.call('POST', BASE + '/releases/' + rid + '/rollout/euis', body={'kind': args.kind, 'euis': euis}))
        else:
            emit(api.call('DELETE', BASE + '/releases/' + rid + '/rollout/euis', body={'euis': euis}))


def events(api, args):
    if bool(args.release_id) == bool(args.eui):
        raise SkillError('Provide exactly one of --release-id or --eui.')
    query = {'release_id': release_id(args.release_id) if args.release_id else None,
             'eui': eui_list([args.eui])[0] if args.eui else None, 'event': args.event, **paging(args)}
    emit(api.call('GET', BASE + '/events', query))


def add_paging(parser):
    parser.add_argument('--limit', type=int, help='Page size 1-100')
    parser.add_argument('--cursor', help='next_cursor from the previous page')


def parser():
    root = argparse.ArgumentParser(description='Manage your CodeCraft community OTA products, releases, rollout and events.')
    groups = root.add_subparsers(dest='group', required=True)

    p = groups.add_parser('products').add_subparsers(dest='action', required=True)
    item = p.add_parser('list')
    add_paging(item)
    item = p.add_parser('create')
    item.add_argument('--key', required=True)
    item.add_argument('--name', required=True)
    item.add_argument('--board-family')
    item = p.add_parser('update')
    item.add_argument('--key', required=True)
    item.add_argument('--name')
    item.add_argument('--board-family')
    item.add_argument('--status', choices=('active', 'disabled'))
    item.add_argument('--confirm', action='store_true')
    item = p.add_parser('delete')
    item.add_argument('--key', required=True)
    item.add_argument('--confirm', action='store_true')

    r = groups.add_parser('releases').add_subparsers(dest='action', required=True)
    item = r.add_parser('list')
    item.add_argument('--product-key', required=True)
    item.add_argument('--status', choices=('draft', 'published', 'yanked'))
    add_paging(item)
    item = r.add_parser('upload')
    item.add_argument('--product-key', required=True)
    item.add_argument('--file', required=True, help='Firmware image path (up to 16 MiB)')
    item.add_argument('--version', required=True)
    item.add_argument('--notes')
    item.add_argument('--min-compatible-version')
    item.add_argument('--mandatory', action='store_true')
    item.add_argument('--allow-lower-version', action='store_true', help='Allow a version not higher than the existing highest')
    item = r.add_parser('next-version')
    item.add_argument('--product-key', required=True)
    item.add_argument('--bump', choices=('patch', 'minor', 'major'), default='patch')
    for name in ('publish', 'promote', 'yank', 'delete'):
        item = r.add_parser(name)
        item.add_argument('--release-id', required=True)
        item.add_argument('--confirm', action='store_true')

    o = groups.add_parser('rollout').add_subparsers(dest='action', required=True)
    item = o.add_parser('get')
    item.add_argument('--release-id', required=True)
    item = o.add_parser('set')
    item.add_argument('--release-id', required=True)
    item.add_argument('--mode', required=True, choices=('allowlist', 'percent', 'full'))
    item.add_argument('--percent', type=int)
    item.add_argument('--confirm', action='store_true')
    item = o.add_parser('devices-list')
    item.add_argument('--release-id', required=True)
    item.add_argument('--kind', choices=('allow', 'deny'))
    add_paging(item)
    for name in ('devices-add', 'devices-remove'):
        item = o.add_parser(name)
        item.add_argument('--release-id', required=True)
        if name == 'devices-add':
            item.add_argument('--kind', required=True, choices=('allow', 'deny'))
        item.add_argument('--eui', action='append', help='Device EUI; repeat for several')
        item.add_argument('--eui-file', help='Text file of EUIs separated by whitespace')
        item.add_argument('--confirm', action='store_true')

    item = groups.add_parser('events')
    item.add_argument('--release-id')
    item.add_argument('--eui')
    item.add_argument('--event', choices=EVENTS)
    add_paging(item)
    return root


def main():
    args = parser().parse_args()
    api = OTAAPI()
    {'products': products, 'releases': releases, 'rollout': rollout, 'events': events}[args.group](api, args)


if __name__ == '__main__':
    try:
        main()
    except (SkillError, OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, http.client.HTTPException) as error:
        # Never print low-level exception text: it can contain credentials or private paths.
        print(str(error) if isinstance(error, SkillError) else 'Invalid input or file; no automatic retry.', file=sys.stderr)
        raise SystemExit(1) from None
