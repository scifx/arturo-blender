"""
paths.py - path manipulation builtins.

Port of ``src/library/Paths.nim`` (upstream Arturo, pinned revision
``c39990de95b7bdc0b99ad58bc072bafa33b9f43f``): ``absolute``,
``absolute?``, ``extract``, ``list`` and ``relative``.

``normalize``.
"""
from __future__ import annotations
from ..py import pymeta

import os
import re

from .. import values as V
from ..evaluator import ArturoError, MISSING
from . import attr_present, attr_true, builtin, impl, inplace
from ._paths import base_dir, path_of


def _normalized(path: str) -> str:
    """Nim RTL ``normalizedPath`` (posix flavour).

    Splits on ``/``, drops ``.``/empty components, folds ``..`` against the
    accumulated stack (keeping leading ``..`` for relative paths, dropping
    them for absolute paths).
    """
    if path == "":
        return ""
    is_abs = path.startswith("/")
    parts: list[str] = []
    for piece in path.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if parts:
                if parts[-1] == "..":
                    parts.append(piece)
                else:
                    parts.pop()
            elif not is_abs:
                parts.append(piece)
        else:
            parts.append(piece)
    if is_abs:
        return "/" + "/".join(parts)
    if parts:
        return "/".join(parts)
    return "."


def _normalize_exe(path: str) -> str:
    """Nim RTL ``normalizeExe`` (posix): prepend ``./`` when there's no
    directory component and the name isn't ``.``/``..``."""
    if path and "/" not in path and path not in (".", ".."):
        return "./" + path
    return path


@pymeta(args={"path": [":string", ":literal", ":pathliteral"]}, returns=[":string", ":nothing"],
        doc="get normalized version of given path",
        example=[
            "normalize \"one/../two/../../three\"\n; => ../three\n\nnormalize \"~/one/../two/../../three\"\n; => three",
            "normalize.tilde \"~/one/../two/../../three\"\n; => /Users/three\n\nnormalize.tilde \"~/Documents\"\n; => /Users/drkameleon/Documents",
            "normalize.executable \"myscript\"\n; => ./myscript",
        ],
        attrs={"executable": {"types": [":logical"], "description": "treat path as executable"}, "tilde": {"types": [":logical"], "description": "expand tildes in path"}})
@impl("normalize")
def _normalize(ev, args):
    value, setter = inplace(ev, args[0])
    text = V.to_string(value)
    if attr_true(ev, "tilde"):
        text = os.path.expanduser(text)
    if attr_true(ev, "executable"):
        # upstream only expands tildes + applies normalizeExe;
        # it does not call normalizedPath here
        text = _normalize_exe(text)
    else:
        text = _normalized(text)
    result = V.String(text)
    if setter:
        setter(result)
    return result


@pymeta(args={"path": [":string"]}, returns=":string",
        doc="get absolute path for given path, based on current script's location",
        example=[
            "; we are in folder: /Users/admin/Desktop\n; and have a file at: /Users/admin/Desktop/subfolder/test.txt\n\nprint absolute \"../subfolder/test.txt\"\n; /Users/admin/subfolder/test.txt\n\nprint absolute \"./test.txt\"\n; /Users/admin/Desktop/test.txt",
        ],
        attrs={})
@impl("absolute")
def _absolute_path(ev, args):
    # Upstream: normalizedPath(joinPath(getCurrentDir(),
    #                              joinPath(currentFrame().folder, x.s)))
    # (this faithfully reproduces upstream's double-count when the script was
    # opened via an absolute argv path - see Paths.nim)
    text = V.to_string(args[0])
    joined = _nim_join(_frame_folder(ev), text)
    full = _nim_join(os.getcwd(), joined)
    return V.String(_normalized(full))


@pymeta(args={"path": [":string"]}, returns=":logical",
        doc="check if given path is an absolute path",
        example=[
            "absolute? \"/usr/bin\"        ; => true\nabsolute? \"usr/bin\"         ; => false",
        ],
        attrs={})
@builtin("absolute?", arity=1)
def _absolute_q(ev, args):
    return V.Logical(os.path.isabs(V.to_string(args[0])))


# upstream `helpers/url.nim:isUrl`: two anchored regexes, tried in order.
# The character classes are deliberately permissive (`[\w\-._~:/?#[\]@!$&'()*+,;=%]`)
# and Unicode-aware - note that `%` is inside the class, which is why a query
# string stays part of the URL instead of turning it into a path.
_URL_SCHEME_RE = re.compile(
    r"^https?://(?:[\w\-._~!$&'()*+,;=:%]*@)?"
    r"(?:[\w][\w.\-]*|\[[0-9a-fA-F:.]+\])(?::\d*)?"
    r"(?:[/?#][\w\-._~:/?#\[\]@!$&'()*+,;=%]*)?$")
_URL_LOCALHOST_RE = re.compile(
    r"^localhost:\d+(?:[/?#][\w\-._~:/?#\[\]@!$&'()*+,;=%]*)?$")


def _is_url(text: str) -> bool:
    if not (text.startswith("http") or text.startswith("localhost:")):
        return False
    return bool(_URL_LOCALHOST_RE.match(text) or _URL_SCHEME_RE.match(text))


def _parse_url_components(text: str) -> "dict[str, str]":
    """RFC-3986-ish split mirroring Nim's ``uri.parseUri`` semantics."""
    scheme = ""
    rest = text
    match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*)://", text)
    if match:
        scheme = match.group(1)
        rest = text[match.end():]
    anchor = ""
    if "#" in rest:
        rest, anchor = rest.split("#", 1)
    query = ""
    if "?" in rest:
        rest, query = rest.split("?", 1)
    idx = rest.find("/")
    if idx == -1:
        authority, path = rest, ""
    else:
        authority, path = rest[:idx], rest[idx:]
    user = password = ""
    if "@" in authority:
        userinfo, authority = authority.rsplit("@", 1)
        if ":" in userinfo:
            user, password = userinfo.split(":", 1)
        else:
            user = userinfo
    host = authority
    port = ""
    if authority.startswith("["):
        # IPv6 literal: Nim's `parseUri` keeps the address, not the brackets
        close = authority.find("]")
        if close != -1:
            host = authority[1:close]
            rest_after = authority[close + 1:]
            if rest_after.startswith(":"):
                port = rest_after[1:]
            authority = authority[:close + 1]
    if ":" in authority and not authority.startswith("["):
        host, port = authority.rsplit(":", 1)
    return {"scheme": scheme, "host": host, "port": port, "user": user,
            "password": password, "path": path, "query": query, "anchor": anchor}


def _rgb_to_hsl(r: int, g: int, b: int):
    rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
    hi, lo = max(rn, gn, bn), min(rn, gn, bn)
    lum = (hi + lo) / 2.0
    if hi == lo:
        return 0.0, 0.0, lum
    delta = hi - lo
    sat = delta / (2.0 - hi - lo) if lum > 0.5 else delta / (hi + lo)
    if hi == rn:
        hue = (gn - bn) / delta + (6.0 if gn < bn else 0.0)
    elif hi == gn:
        hue = (bn - rn) / delta + 2.0
    else:
        hue = (rn - gn) / delta + 4.0
    return hue * 60.0, sat, lum


def _rgb_to_hsv(r: int, g: int, b: int):
    rn, gn, bn = r / 255.0, g / 255.0, b / 255.0
    hi, lo = max(rn, gn, bn), min(rn, gn, bn)
    delta = hi - lo
    if hi == 0.0:
        sat = 0.0
    else:
        sat = delta / hi
    if delta == 0.0:
        hue = 0.0
    elif hi == rn:
        hue = (gn - bn) / delta + (6.0 if gn < bn else 0.0)
    elif hi == gn:
        hue = (bn - rn) / delta + 2.0
    else:
        hue = (rn - gn) / delta + 4.0
    return hue * 60.0, sat, hi


def _extract_color(ev, value):
    from .. import values as _V

    packed = _V.color_to_int(value.data)
    r = (packed >> 24) & 0xFF
    g = (packed >> 16) & 0xFF
    b = (packed >> 8) & 0xFF
    a = packed & 0xFF
    if attr_present(ev, "red") is not MISSING:
        return V.Integer(r)
    if attr_present(ev, "green") is not MISSING:
        return V.Integer(g)
    if attr_present(ev, "blue") is not MISSING:
        return V.Integer(b)
    if attr_present(ev, "alpha") is not MISSING:
        return V.Integer(a)
    if attr_present(ev, "hsl") is not MISSING:
        h, s, lum = _rgb_to_hsl(r, g, b)
        return V.Dictionary({"hue": V.Integer(int(h)),
                             "saturation": V.Floating(s),
                             "luminosity": V.Floating(lum)})
    if attr_present(ev, "hsv") is not MISSING:
        h, s, v = _rgb_to_hsv(r, g, b)
        return V.Dictionary({"hue": V.Integer(int(h)),
                             "saturation": V.Floating(s),
                             "value": V.Floating(v)})
    if attr_present(ev, "hue") is not MISSING:
        return V.Integer(int(_rgb_to_hsl(r, g, b)[0]))
    if attr_present(ev, "saturation") is not MISSING:
        return V.Floating(_rgb_to_hsl(r, g, b)[1])
    if attr_present(ev, "luminosity") is not MISSING:
        return V.Floating(_rgb_to_hsl(r, g, b)[2])
    return V.Dictionary({"red": V.Integer(r), "green": V.Integer(g),
                         "blue": V.Integer(b), "alpha": V.Integer(a)})


@pymeta(args={"path": [":string", ":color"]}, returns=[":string", ":dictionary"],
        doc="extract components from path, url, or color",
        example=[
            "path: \"/this/is/some/path.txt\"\n\nprint extract.directory path        ; /this/is/some\nprint extract.basename path         ; path.txt\nprint extract.filename path         ; path\nprint extract.extension path        ; .txt\n\nprint extract path \n; [directory:/this/is/some basename:path.txt filename:path extension:.txt]",
            "url: \"http://subdomain.website.com:8080/path/to/file.php?q=something#there\"\n\nprint extract.scheme url            ; http\nprint extract.host url              ; subdomain.website.com\nprint extract.port url              ; 8080\nprint extract.user url              ; \nprint extract.password url          ;\nprint extract.path url              ; /path/to/file.php\nprint extract.query url             ; q=something\nprint extract.anchor url            ; there\n\nprint extract url\n; [scheme:http host:subdomain.website.com port:8080 user: password: path:/path/to/file.php query:q=something anchor:there]",
            "extract #magenta\n; => [red:255 green:0 blue:255]\n\nextract.red #FF126D\n; => 255\n\nextract.hsl #magenta\n; => [hue:300 saturation:1.0 luminosity:0.5]\n\nextract.hue #magenta\n; => 300",
        ],
        attrs={"scheme": {"types": [":logical"], "description": "get scheme field from URL"}, "host": {"types": [":logical"], "description": "get host field from URL"}, "port": {"types": [":logical"], "description": "get port field from URL"}, "user": {"types": [":logical"], "description": "get user field from URL"}, "password": {"types": [":logical"], "description": "get password field from URL"}, "path": {"types": [":logical"], "description": "get path field from URL"}, "query": {"types": [":logical"], "description": "get query field from URL"}, "anchor": {"types": [":logical"], "description": "get anchor field from URL"}, "extension": {"types": [":logical"], "description": "get path extension"}, "filename": {"types": [":logical"], "description": "get path filename"}, "basename": {"types": [":logical"], "description": "get path basename (filename+extension)"}, "directory": {"types": [":logical"], "description": "get path directory"}, "red": {"types": [":logical"], "description": "get red component from color"}, "green": {"types": [":logical"], "description": "get green component from color"}, "blue": {"types": [":logical"], "description": "get blue component from color"}, "alpha": {"types": [":logical"], "description": "get alpha component from color"}, "hsl": {"types": [":logical"], "description": "get HSL representation from color"}, "hsv": {"types": [":logical"], "description": "get HSV representation from color"}, "hue": {"types": [":logical"], "description": "get hue component from color"}, "saturation": {"types": [":logical"], "description": "get saturation component from color"}, "luminosity": {"types": [":logical"], "description": "get luminosity component from color"}})
@impl("extract")
def _extract(ev, args):
    target = args[0]
    if target.kind == "color":
        return _extract_color(ev, target)
    path = path_of(target)
    if _is_url(path):
        details = _parse_url_components(path)
        for key in ("scheme", "host", "port", "user", "password",
                    "path", "query", "anchor"):
            if attr_present(ev, key) is not MISSING:
                return V.String(details[key])
        return V.Dictionary({key: V.String(value)
                             for key, value in details.items()})
    for key in ("extension", "filename", "basename", "directory"):
        if attr_present(ev, key) is not MISSING:
            return _extract_part(path, key)
    return V.Dictionary({
        "directory": V.String(os.path.dirname(path)),
        "basename": V.String(os.path.basename(path)),
        "filename": V.String(os.path.splitext(os.path.basename(path))[0]),
        "extension": V.String(os.path.splitext(path)[1]),
    })


def _extract_part(path: str, key: str) -> V.Value:
    if key == "filename":
        return V.String(os.path.splitext(os.path.basename(path))[0])
    if key in ("file", "basename"):
        return V.String(os.path.basename(path))
    if key == "directory":
        return V.String(os.path.dirname(path) or ".")
    if key == "extension":
        return V.String(os.path.splitext(path)[1])
    if key == "filename-with-extension":
        return V.String(os.path.basename(path))
    if key == "name":
        return V.String(os.path.splitext(os.path.basename(path))[0])
    return V.String(path)


def _nim_join(a: str, b: str) -> str:
    """Nim ``os.joinPath`` flavour: plain ``/``-joined concatenation.

    Unlike :func:`os.path.join` a leading slash in ``b`` does *not* discard
    ``a`` - it just concatenates (``normalizedPath`` cleans up afterwards).
    """
    if not a:
        return b
    if not b:
        return a
    if a.endswith("/"):
        return a + b
    return a + "/" + b


def _frame_folder(ev) -> str:
    """``currentFrame().folder`` - the script folder *as passed* on the command line.

    For a plain ``artu script.art`` invocation this is an empty string; for an
    absolute path it is the directory part of the path as typed (un-normalised).
    """
    frames = getattr(getattr(ev, "ctx", None), "path", None)
    if frames:
        import os.path as _p

        return _p.dirname(frames[-1])
    return ""


@pymeta(args={"path": [":string"]}, returns=":block",
        doc="get files in given path",
        example=[
            "loop list \".\" 'file [\n    print file\n]\n\n; tests\n; var\n; data.txt",
        ],
        attrs={"recursive": {"types": [":logical"], "description": "perform recursive search"}, "relative": {"types": [":logical"], "description": "get relative paths"}})
@builtin("list", arity=1)
def _list(ev, args):
    path = path_of(args[0])
    only_rel = attr_true(ev, "relative")
    recursive = attr_true(ev, "recursive")
    # upstream runs the joined path through ``normalizedPath``, so a leading
    # ``./`` never survives into the returned entries (``list "./dir"`` ->
    # ``dir/a``, not ``./dir/a``)
    prefix = "" if only_rel else _normalized(_nim_join(path, ""))
    if prefix and not prefix.endswith("/"):
        prefix = prefix + "/"
    out = []
    try:
        if recursive:
            # upstream is ``walkDirRec``: OS order, no sorting, and *files
            # only* - recursion yields paths, never bare directories
            entries = []
            for root, _dirs, files in os.walk(path):
                for name in files:
                    full = os.path.join(root, name)
                    rel = os.path.relpath(full, path)
                    entries.append(rel if only_rel else _nim_join(path, rel))
            out = [V.String(e) for e in entries]
        else:
            # upstream is ``walkDir``: the OS iteration order is the contract
            # (``lib.files``/``cmdline`` goldens depend on it), never sorted
            for name in os.listdir(path):
                out.append(V.String(name if only_rel else prefix + name))
    except OSError as exc:
        raise ArturoError("File Error", str(exc))
    return V.Block(out)


@pymeta(args={"path": [":string"]}, returns=":string",
        doc="get relative path for given path, based on current script's location",
        example=[
            "; we are in folder: /Users/admin/Desktop\n\nprint relative \"test.txt\"\n; /Users/admin/Desktop/test.txt",
        ],
        attrs={})
@builtin("relative", arity=1)
def _relative(ev, args):
    path = path_of(args[0])
    return V.String(_nim_join(_frame_folder(ev), path))
