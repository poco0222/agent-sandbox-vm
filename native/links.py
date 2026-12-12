"""The URL app delegates parsing to Claude Code. Its terminal must re-enter the same launcher."""
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from urllib.parse import parse_qsl, urlsplit


def validate_uri(raw):
    if (len(raw) > 8192 or not raw.startswith('claude-cli://open') or
            re.search(r'[\s\x00-\x1f\x7f\\#]|%(?![\da-fA-F]{2})', raw)):
        raise ValueError
    url = urlsplit(raw)
    if url.netloc != 'open' or url.path not in ('', '/'):
        raise ValueError
    pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True, errors='strict', max_num_fields=8)
    if len(dict(pairs)) != len(pairs):
        raise ValueError
    for key, value in pairs:
        if (key not in ('repo', 'cwd', 'prompt', 'session', 'source', 'ref') or not value or
                re.search(r'[\x00-\x1f\x7f-\x9f\\]|%[0-9a-fA-F]{2}', value) or value.startswith('-')):
            raise ValueError
        if key == 'cwd' and (not value.startswith('/') or '..' in Path(value).parts):
            raise ValueError
        if key not in ('prompt', 'cwd') and (not re.fullmatch(r'[\w./-]+', value) or '..' in value):
            raise ValueError


def terminal_command(tool, args, launcher, binary):
    # Never replay an incoming AppleScript, executable, shell fragment or terminal option.
    if tool == 'osascript' and len(args) == 2 and args[0] == '-e':
        lines = re.findall(r'(?mi)^\s*(?:do script|write text)\s+("(?:[^"\\]|\\.)*")\s*$', args[1])
        if len(lines) != 1 or re.search(r'(?i)\b(?:do shell script|run script|load script)\b', args[1]):
            raise ValueError
        tokens = shlex.split(json.loads(lines[0]))
    elif tool == 'open' and args[:1] == ['-na'] and args[2:3] == ['--args']:
        index = args.index('--deep-link-origin')
        if index < 4:
            raise ValueError
        tokens = args[index - 1:]
    else:
        raise ValueError
    if (len(tokens) < 2 or not Path(tokens[0]).is_absolute() or Path(tokens[0]).resolve() != Path(binary).resolve() or
            tokens[1] != '--deep-link-origin' or len(tokens) > 24):
        raise ValueError
    for arg in tokens[2:]:
        if ((arg.startswith('-') and arg not in ('--', '--resume', '--continue', '--add-dir', '--prefill'))
                or re.search(r'[\x00-\x1f\x7f]', arg)):
            raise ValueError
    # Terminal receives one quoted argv vector, irrespective of the sender's chosen terminal.
    command = shlex.join([launcher, *tokens[1:]])
    return ['/usr/bin/osascript', '-e', 'on run argv', '-e', 'set launchCommand to item 1 of argv',
            '-e', 'tell application "Terminal"', '-e', 'activate', '-e', 'do script launchCommand',
            '-e', 'end tell', '-e', 'end run', command]


def default_handler():
    script = """
ObjC.import('AppKit')
const url = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString('claude-cli://open'))
const path = ObjC.unwrap(url) ? ObjC.unwrap(url.path) : null
JSON.stringify(path ? [path,ObjC.unwrap($.NSBundle.bundleWithURL(url).bundleIdentifier)] : [])
"""
    result = subprocess.check_output(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script],
                                     stderr=subprocess.PIPE, timeout=6)
    owner = json.loads(result)
    if owner and (not isinstance(owner, list) or len(owner) != 2 or not Path(owner[0]).is_absolute()
                  or not re.fullmatch(r'[\w.-]+', owner[1])):
        raise ValueError
    return tuple(owner)


def set_handler(target):
    path, bundle = target
    if not Path(path).is_absolute() or not re.fullmatch(r'[\w.-]+', bundle):
        raise ValueError
    script = """
ObjC.import('CoreServices')
function run(args) {
  if ($.LSSetDefaultHandlerForURLScheme($('claude-cli'), $(args[0])) !== 0) throw Error()
}
"""
    subprocess.run(['/usr/bin/osascript', '-l', 'JavaScript', '-e', script, bundle],
                   capture_output=True, check=True, timeout=30)
    if default_handler() != target:
        raise ValueError


def unregister(app, lsregister):
    subprocess.run([lsregister, '-u', str(app)], capture_output=True, check=True, timeout=15)
    if default_handler():
        raise ValueError


if __name__ == '__main__':
    try:
        settings = json.loads((Path(__file__).parent / 'settings.json').read_bytes())
        cmd = terminal_command(sys.argv[1], sys.argv[2:], settings['launcher'], settings['tools']['claude'])
        os.execv(cmd[0], cmd)
    except (OSError, KeyError, ValueError, IndexError):
        sys.exit('无法识别专用终端请求，请从环境入口打开。')
