import re
from copy import deepcopy

from src.config import get_config

SECRET_PATTERNS = [
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"ghp_[A-Za-z0-9]{36,}"),
    re.compile(r"gho_[A-Za-z0-9]{36,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{22,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"token=[A-Za-z0-9\-._~+/]+=*"),
    re.compile(r"https?://[^@\s]+:[^@\s]+@[^\s]+"),
]


def _scrub_secrets(text: str) -> str:
    for pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


# Issue-tracker keys such as "[ABC-1234]". The prefix usually abbreviates the
# organization or product, so it is removed from anything tied to a private repo.
TICKET_KEY = re.compile(r"\[?\b([A-Za-z][A-Za-z0-9]{1,9})-\d+\b\]?:?")

# Upper-case technical terms that look like ticket keys but are not.
TICKET_KEY_ALLOWLIST = {
    "AES", "BASE", "CVE", "ECMA", "ES", "GPT", "HS", "HTTP", "IPV", "ISO",
    "MD", "PEP", "RFC", "RS", "RSA", "SHA", "SSL", "TLS", "UTF", "WCAG",
}

# Private repo and owner names shorter than this are too generic to replace
# safely inside free text (e.g. a repo called "api").
MIN_NAME_LENGTH = 4


def _strip_org_names(text: str, orgs: list[str]) -> str:
    for org in orgs:
        text = re.sub(re.escape(org), "the team", text, flags=re.IGNORECASE)
    return text


def _redact_terms(text: str, terms: list[str]) -> str:
    """Replace user-supplied terms (product, client or system names).

    A term only matches when it is not embedded in a longer word, so a short
    term such as an abbreviation does not mangle unrelated words. Longer terms
    are applied first so they win over shorter ones they contain.
    """
    for term in sorted(terms, key=len, reverse=True):
        text = re.sub(
            rf"(?<![^\W\d_]){re.escape(term)}(?![^\W\d_])",
            "[REDACTED]",
            text,
            flags=re.IGNORECASE,
        )
    return text


def _strip_ticket_keys(text: str, branch: bool = False) -> str:
    """Remove ticket keys. Branch names are matched case-insensitively."""

    def _replace(match: re.Match) -> str:
        prefix = match.group(1)
        if prefix.upper() in TICKET_KEY_ALLOWLIST:
            return match.group(0)
        if not branch and not prefix.isupper():
            return match.group(0)
        return ""

    text = TICKET_KEY.sub(_replace, text)
    text = re.sub(r"\(\s*\)", "", text)
    if branch:
        text = re.sub(r"([/_-])[/_-]+", r"\1", text)
        return text.strip("/_- ") or "unknown"
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip().lstrip(":- ").strip()


def _strip_private_names(text: str, private_map: dict[str, str]) -> str:
    """Replace private repo names (and their owners) mentioned in free text."""
    for full_name, label in private_map.items():
        owner, _, name = full_name.partition("/")
        text = re.sub(re.escape(full_name), label, text, flags=re.IGNORECASE)
        if len(name) >= MIN_NAME_LENGTH:
            text = re.sub(
                rf"(?<![^\W_]){re.escape(name)}(?![^\W_])",
                label,
                text,
                flags=re.IGNORECASE,
            )
        if len(owner) >= MIN_NAME_LENGTH:
            text = re.sub(re.escape(owner), "the team", text, flags=re.IGNORECASE)
    return text


def _sanitize_text(
    text: str,
    orgs: list[str],
    private_map: dict[str, str],
    is_private: bool,
    branch: bool = False,
) -> str:
    # Ticket keys go first: later replacements would break the key pattern.
    if is_private:
        text = _strip_ticket_keys(text, branch=branch)
    text = _strip_private_names(text, private_map)
    text = _strip_org_names(text, orgs)
    text = _redact_terms(text, get_config().redact_terms)
    return _scrub_secrets(text)


def _register_private_repos(items: list[dict], private_map: dict[str, str]) -> None:
    """Assign labels up front so every private name is known before text is scrubbed."""
    for item in items:
        _sanitize_repo(item["repo"], item["is_private"], private_map)


def _sanitize_repo(repo: str, is_private: bool, private_map: dict[str, str]) -> str:
    if not is_private:
        return repo.split("/", 1)[-1]

    if repo not in private_map:
        private_map[repo] = f"private-project-{len(private_map) + 1}"
    return private_map[repo]


def _sanitize_commits(
    commits: list[dict], orgs: list[str], private_map: dict[str, str]
) -> list[dict]:
    result = []

    for commit in commits:
        sanitized = deepcopy(commit)
        sanitized["repo"] = _sanitize_repo(
            commit["repo"], commit["is_private"], private_map
        )
        sanitized["message"] = _sanitize_text(
            commit["message"], orgs, private_map, commit["is_private"]
        )
        result.append(sanitized)

    return result


def _sanitize_pushes(
    pushes: list[dict], orgs: list[str], private_map: dict[str, str]
) -> list[dict]:
    result = []

    for push in pushes:
        sanitized = deepcopy(push)
        sanitized["repo"] = _sanitize_repo(
            push["repo"], push["is_private"], private_map
        )
        sanitized["branch"] = _sanitize_text(
            push["branch"], orgs, private_map, push["is_private"], branch=True
        )
        result.append(sanitized)

    return result


def _sanitize_pull_requests(
    pull_requests: list[dict], orgs: list[str], private_map: dict[str, str]
) -> list[dict]:
    result = []

    for pull_request in pull_requests:
        sanitized = deepcopy(pull_request)
        sanitized["repo"] = _sanitize_repo(
            pull_request["repo"], pull_request["is_private"], private_map
        )
        sanitized["title"] = _sanitize_text(
            pull_request["title"], orgs, private_map, pull_request["is_private"]
        )
        result.append(sanitized)

    return result


def sanitize_commits(commits: list[dict]) -> list[dict]:
    config = get_config()
    private_map: dict[str, str] = {}
    _register_private_repos(commits, private_map)
    return _sanitize_commits(
        commits=commits,
        orgs=config.github_orgs,
        private_map=private_map,
    )


def sanitize_activity(activity: dict) -> dict:
    config = get_config()
    private_map: dict[str, str] = {}
    orgs = config.github_orgs

    for key in ("commits", "pushes", "pull_requests"):
        _register_private_repos(activity.get(key, []), private_map)

    return {
        "commits": _sanitize_commits(
            activity.get("commits", []), orgs, private_map
        ),
        "pushes": _sanitize_pushes(
            activity.get("pushes", []), orgs, private_map
        ),
        "pull_requests": _sanitize_pull_requests(
            activity.get("pull_requests", []), orgs, private_map
        ),
    }
