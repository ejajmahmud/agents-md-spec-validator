"""Core parser and semantic validator for repository AGENTS.md specifications."""
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, List, Optional, Sequence, Set, Tuple


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class AgentsMdValidationError(ValueError):
    """Raised when strict AGENTS.md validation fails."""


@dataclass
class SectionNode:
    level: int
    title: str
    line_no: int
    body_lines: List[str] = field(default_factory=list)
    code_blocks: List[Tuple[str, str, int]] = field(default_factory=list)
    directives: List[Tuple[int, str]] = field(default_factory=list)


@dataclass
class CommandFinding:
    line_no: int
    command: str
    code: str
    severity: Severity
    message: str


@dataclass
class DirectiveConflict:
    topic: str
    line_a: int
    directive_a: str
    line_b: int
    directive_b: str


@dataclass
class ValidationIssue:
    line_no: int
    code: str
    severity: Severity
    message: str


@dataclass
class AgentsMdReport:
    valid: bool
    estimated_tokens: int
    line_count: int
    sections: List[SectionNode] = field(default_factory=list)
    command_findings: List[CommandFinding] = field(default_factory=list)
    conflicts: List[DirectiveConflict] = field(default_factory=list)
    globs_checked: List[str] = field(default_factory=list)
    errors: List[ValidationIssue] = field(default_factory=list)
    warnings: List[ValidationIssue] = field(default_factory=list)


_HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
_FENCE_START_RE = re.compile(r"^```([A-Za-z0-9_+-]*)\s*$")
_BULLET_RE = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.+?)\s*$")
_SCOPE_LINE_RE = re.compile(
    r"(?i)(?:^|\b)(?:scope|applies\s+to|directory|paths?|glob)\s*:\s*`?([^`\n]+?)`?\s*$"
)
_INLINE_GLOB_RE = re.compile(r"`([^`\s]*(?:\*|\?|\[[^\]]+\])[^`\s]*)`")

_REQUIRED_SECTION_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "commands": ("command", "build", "test", "setup", "install", "dev", "verify"),
    "conventions": ("style", "convention", "code", "guideline", "rule", "standard"),
}

_SHELL_LANGS: Set[str] = {"", "sh", "bash", "zsh", "shell", "console", "pwsh", "powershell"}

_UNSAFE_CMD_PATTERNS: Tuple[Tuple[re.Pattern, str, Severity, str], ...] = (
    (
        re.compile(r"(?i)\brm\s+-[a-z]*r[a-z]*f\b\s+(?:/(?:\s|$)|\*|~|\.\.)"),
        "DESTRUCTIVE_RM",
        Severity.ERROR,
        "Destructive recursive rm targeting root, wildcard, home, or parent path",
    ),
    (
        re.compile(r"(?i)\bcurl\b[^|\n]*\|\s*(?:sh|bash|zsh|python)\b"),
        "PIPE_CURL_TO_SHELL",
        Severity.ERROR,
        "Piping remote curl output directly into a shell interpreter is unsafe",
    ),
    (
        re.compile(r"(?i)\bwget\b[^|\n]*\|\s*(?:sh|bash|zsh)\b"),
        "PIPE_WGET_TO_SHELL",
        Severity.ERROR,
        "Piping remote wget output directly into a shell interpreter is unsafe",
    ),
    (
        re.compile(r"(?i)\bsudo\b"),
        "SUDO_USAGE",
        Severity.WARNING,
        "Avoid sudo in agent build/test commands; use sandboxed or user-local environments",
    ),
    (
        re.compile(r"(?i)--no-verify\b"),
        "SKIP_GIT_HOOKS",
        Severity.ERROR,
        "Do not instruct agents to bypass git verification hooks with --no-verify",
    ),
    (
        re.compile(r"(?i)\bgit\s+push\b[^\n]*(?:--force\b|-f\b)"),
        "FORCE_PUSH",
        Severity.ERROR,
        "Do not include force-push directives in AGENTS.md commands",
    ),
    (
        re.compile(r"(?i)\b(?:apt-get|apt|yum|dnf)\s+install\b(?![^\n]*(?:-y|--yes))"),
        "INTERACTIVE_INSTALL",
        Severity.WARNING,
        "Package install command lacks -y/--yes flag and may hang non-interactive agents",
    ),
    (
        re.compile(r"(?i)\bgit\s+reset\s+--hard\b"),
        "HARD_RESET",
        Severity.WARNING,
        "git reset --hard can destroy uncommitted user work",
    ),
)

_CONFLICT_POLARITIES: Tuple[Tuple[str, re.Pattern, re.Pattern], ...] = (
    (
        "indentation",
        re.compile(r"(?i)\b(?:always\s+use|prefer|use)\s+tabs\b"),
        re.compile(r"(?i)\b(?:always\s+use|prefer|use)\s+(?:\d+\s+)?spaces\b"),
    ),
    (
        "package_manager_js",
        re.compile(r"(?i)\b(?:always\s+use|must\s+use|only\s+use)\s+pnpm\b"),
        re.compile(r"(?i)\b(?:always\s+use|must\s+use|only\s+use)\s+(?:npm|yarn)\b"),
    ),
    (
        "mocking_policy",
        re.compile(r"(?i)\b(?:never|do\s+not|avoid)\s+(?:use\s+)?mocks?\b"),
        re.compile(r"(?i)\b(?:always|must)\s+(?:use\s+)?mocks?\b"),
    ),
    (
        "type_annotations",
        re.compile(r"(?i)\b(?:require|always\s+add|enforce)\s+(?:strict\s+)?type\s+(?:hints|annotations)\b"),
        re.compile(r"(?i)\b(?:omit|avoid|never\s+use)\s+type\s+(?:hints|annotations)\b"),
    ),
    (
        "docstrings",
        re.compile(r"(?i)\b(?:always\s+write|require)\s+docstrings\b"),
        re.compile(r"(?i)\b(?:omit|skip|never\s+write|no)\s+docstrings\b"),
    ),
    (
        "commit_signing",
        re.compile(r"(?i)\b(?:always|must)\s+run\s+tests\b"),
        re.compile(r"(?i)\b(?:skip|do\s+not\s+run|never\s+run)\s+tests\b"),
    ),
)


def estimate_tokens(text: str) -> int:
    """Estimate LLM token count using a deterministic word/character hybrid heuristic."""
    if not text:
        return 0
    char_est = math.ceil(len(text) / 4.0)
    words = len(re.findall(r"\S+", text))
    word_est = math.ceil(words * 1.33)
    return max(1, (char_est + word_est) // 2)


def validate_scope_glob(glob_expr: str) -> Optional[str]:
    """Validate a directory scope glob expression; return error message or None."""
    expr = glob_expr.strip()
    if not expr:
        return "Empty directory scope glob"
    if "\x00" in expr:
        return "Null byte in glob expression"
    if expr.startswith("/") or re.match(r"^[A-Za-z]:[/\\]", expr):
        return f"Scope glob must be repo-relative, got absolute path {expr!r}"
    if "\\" in expr:
        return f"Scope glob should use POSIX '/' separators, got {expr!r}"
    parts = [p for p in expr.split("/") if p]
    if ".." in parts:
        return f"Parent traversal '..' is disallowed in scope glob {expr!r}"
    if "***" in expr:
        return f"Invalid triple-star wildcard '***' in scope glob {expr!r}"
    depth = 0
    escaped = False
    for ch in expr:
        if escaped:
            escaped = False
            continue
        if ch == "\\":
            escaped = True
            continue
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth < 0:
                return f"Unbalanced ']' in scope glob {expr!r}"
    if depth != 0:
        return f"Unclosed '[' character class in scope glob {expr!r}"
    return None


class AgentsMdValidator:
    """Validates AGENTS.md manifests for structure, command hygiene, globs, conflicts, and budget."""

    def __init__(
        self,
        warn_tokens: int = 3500,
        max_tokens: int = 8000,
        require_sections: bool = True,
        require_test_command: bool = True,
    ) -> None:
        if warn_tokens <= 0 or max_tokens < warn_tokens:
            raise ValueError("max_tokens must be >= warn_tokens > 0")
        self.warn_tokens = warn_tokens
        self.max_tokens = max_tokens
        self.require_sections = require_sections
        self.require_test_command = require_test_command

    def _parse_sections(self, text: str) -> Tuple[List[SectionNode], List[ValidationIssue]]:
        lines = text.splitlines()
        sections: List[SectionNode] = []
        issues: List[ValidationIssue] = []
        current = SectionNode(level=0, title="__preamble__", line_no=1)
        in_fence = False
        fence_lang = ""
        fence_start = 0
        fence_buf: List[str] = []

        for idx, line in enumerate(lines, start=1):
            if not in_fence:
                fence_m = _FENCE_START_RE.match(line)
                if fence_m:
                    in_fence = True
                    fence_lang = fence_m.group(1).lower()
                    fence_start = idx
                    fence_buf = []
                    continue
                head_m = _HEADING_RE.match(line)
                if head_m:
                    if current.title != "__preamble__" or current.body_lines or current.code_blocks:
                        sections.append(current)
                    level = len(head_m.group(1))
                    title = head_m.group(2).strip()
                    if sections and level > sections[-1].level + 1:
                        issues.append(ValidationIssue(
                            idx,
                            "HEADING_SKIP",
                            Severity.WARNING,
                            f"Heading level jumped from H{sections[-1].level} to H{level} at {title!r}",
                        ))
                    current = SectionNode(level=level, title=title, line_no=idx)
                    continue
                current.body_lines.append(line)
                bullet_m = _BULLET_RE.match(line)
                if bullet_m:
                    current.directives.append((idx, bullet_m.group(1).strip()))
            else:
                if line.strip() == "```":
                    current.code_blocks.append((fence_lang, "\n".join(fence_buf), fence_start))
                    in_fence = False
                    fence_lang = ""
                    fence_buf = []
                else:
                    fence_buf.append(line)

        if in_fence:
            issues.append(ValidationIssue(
                fence_start,
                "UNCLOSED_CODE_FENCE",
                Severity.ERROR,
                f"Unclosed fenced code block starting at line {fence_start}",
            ))
        if current.title != "__preamble__" or current.body_lines or current.code_blocks:
            sections.append(current)
        return sections, issues

    def _audit_commands(
        self, sections: Sequence[SectionNode]
    ) -> Tuple[List[CommandFinding], bool]:
        findings: List[CommandFinding] = []
        has_test_or_lint = False
        test_re = re.compile(
            r"(?i)\b(?:pytest|unittest|npm\s+test|pnpm\s+test|yarn\s+test|cargo\s+test|"
            r"go\s+test|mvn\s+test|gradle\s+test|ruff|flake8|mypy|eslint|tsc)\b"
        )
        for sec in sections:
            for lang, block, start_line in sec.code_blocks:
                if lang not in _SHELL_LANGS:
                    continue
                for offset, raw_cmd in enumerate(block.splitlines(), start=1):
                    cmd = raw_cmd.strip()
                    if not cmd or cmd.startswith("#"):
                        continue
                    line_no = start_line + offset
                    if test_re.search(cmd):
                        has_test_or_lint = True
                    for pattern, code, sev, msg in _UNSAFE_CMD_PATTERNS:
                        if pattern.search(cmd):
                            findings.append(CommandFinding(line_no, cmd, code, sev, msg))
            for line_no, directive in sec.directives:
                if test_re.search(directive):
                    has_test_or_lint = True
        return findings, has_test_or_lint

    def _audit_globs(
        self, text: str, sections: Sequence[SectionNode]
    ) -> Tuple[List[str], List[ValidationIssue]]:
        checked: List[str] = []
        issues: List[ValidationIssue] = []
        seen: Set[Tuple[int, str]] = set()
        for sec in sections:
            m_head = _SCOPE_LINE_RE.search(sec.title)
            if m_head:
                for raw_g in m_head.group(1).split(","):
                    g = raw_g.strip().strip("`")
                    if g and (sec.line_no, g) not in seen:
                        seen.add((sec.line_no, g))
                        checked.append(g)
                        err = validate_scope_glob(g)
                        if err:
                            issues.append(ValidationIssue(sec.line_no, "INVALID_SCOPE_GLOB", Severity.ERROR, err))
        for idx, line in enumerate(text.splitlines(), start=1):
            m_line = _SCOPE_LINE_RE.search(line)
            if m_line:
                for raw_g in m_line.group(1).split(","):
                    g = raw_g.strip().strip("`")
                    if g and (idx, g) not in seen:
                        seen.add((idx, g))
                        checked.append(g)
                        err = validate_scope_glob(g)
                        if err:
                            issues.append(ValidationIssue(idx, "INVALID_SCOPE_GLOB", Severity.ERROR, err))
            for m_inline in _INLINE_GLOB_RE.finditer(line):
                g = m_inline.group(1).strip()
                if g and (idx, g) not in seen:
                    seen.add((idx, g))
                    checked.append(g)
                    err = validate_scope_glob(g)
                    if err:
                        issues.append(ValidationIssue(idx, "INVALID_SCOPE_GLOB", Severity.ERROR, err))
        return checked, issues

    def _detect_conflicts(self, sections: Sequence[SectionNode]) -> List[DirectiveConflict]:
        all_directives: List[Tuple[int, str]] = []
        for sec in sections:
            all_directives.extend(sec.directives)
        conflicts: List[DirectiveConflict] = []
        for topic, pat_a, pat_b in _CONFLICT_POLARITIES:
            matches_a = [(ln, txt) for ln, txt in all_directives if pat_a.search(txt)]
            matches_b = [(ln, txt) for ln, txt in all_directives if pat_b.search(txt)]
            if matches_a and matches_b:
                ln_a, txt_a = matches_a[0]
                ln_b, txt_b = matches_b[0]
                conflicts.append(DirectiveConflict(topic, ln_a, txt_a, ln_b, txt_b))
        return conflicts

    def validate_text(self, text: str, strict: bool = False) -> AgentsMdReport:
        """Validate an AGENTS.md string and return a structured report."""
        errors: List[ValidationIssue] = []
        warnings: List[ValidationIssue] = []

        if not text or not text.strip():
            errors.append(ValidationIssue(1, "EMPTY_MANIFEST", Severity.ERROR, "AGENTS.md manifest is empty"))
            report = AgentsMdReport(valid=False, estimated_tokens=0, line_count=0, errors=errors)
            if strict:
                raise AgentsMdValidationError(errors[0].message)
            return report

        sections, parse_issues = self._parse_sections(text)
        for iss in parse_issues:
            (errors if iss.severity == Severity.ERROR else warnings).append(iss)

        real_sections = [s for s in sections if s.title != "__preamble__"]
        if not real_sections:
            errors.append(ValidationIssue(1, "NO_HEADINGS", Severity.ERROR, "AGENTS.md must define Markdown headings"))
        elif real_sections[0].level != 1:
            warnings.append(ValidationIssue(
                real_sections[0].line_no,
                "MISSING_H1_ROOT",
                Severity.WARNING,
                "Manifest should start with a top-level H1 heading",
            ))

        if self.require_sections and real_sections:
            lower_titles = [s.title.lower() for s in real_sections]
            for req_key, keywords in _REQUIRED_SECTION_KEYWORDS.items():
                if not any(any(kw in t for kw in keywords) for t in lower_titles):
                    warnings.append(ValidationIssue(
                        1,
                        f"MISSING_{req_key.upper()}_SECTION",
                        Severity.WARNING,
                        f"Recommended section covering {req_key} ({', '.join(keywords[:3])}) not found",
                    ))

        seen_directives: Dict[str, int] = {}
        for sec in sections:
            for ln, d in sec.directives:
                norm = re.sub(r"\s+", " ", d.lower()).strip()
                if norm in seen_directives:
                    warnings.append(ValidationIssue(
                        ln,
                        "DUPLICATE_DIRECTIVE",
                        Severity.WARNING,
                        f"Directive duplicates line {seen_directives[norm]}: {d!r}",
                    ))
                else:
                    seen_directives[norm] = ln

        cmd_findings, has_test_cmd = self._audit_commands(sections)
        for cf in cmd_findings:
            iss = ValidationIssue(cf.line_no, cf.code, cf.severity, cf.message)
            (errors if cf.severity == Severity.ERROR else warnings).append(iss)

        if self.require_test_command and not has_test_cmd:
            warnings.append(ValidationIssue(
                1,
                "MISSING_VERIFICATION_CMD",
                Severity.WARNING,
                "No recognized test or lint verification command found in AGENTS.md",
            ))

        globs_checked, glob_issues = self._audit_globs(text, sections)
        for gi in glob_issues:
            (errors if gi.severity == Severity.ERROR else warnings).append(gi)

        conflicts = self._detect_conflicts(sections)
        for c in conflicts:
            errors.append(ValidationIssue(
                c.line_b,
                "CONFLICTING_DIRECTIVES",
                Severity.ERROR,
                f"Conflicting {c.topic} directives at lines {c.line_a} and {c.line_b}",
            ))

        tokens = estimate_tokens(text)
        if tokens > self.max_tokens:
            errors.append(ValidationIssue(
                1,
                "TOKEN_BUDGET_EXCEEDED",
                Severity.ERROR,
                f"Estimated {tokens} tokens exceeds max_tokens={self.max_tokens}",
            ))
        elif tokens > self.warn_tokens:
            warnings.append(ValidationIssue(
                1,
                "TOKEN_BUDGET_HIGH",
                Severity.WARNING,
                f"Estimated {tokens} tokens exceeds recommended {self.warn_tokens} token budget",
            ))

        report = AgentsMdReport(
            valid=len(errors) == 0,
            estimated_tokens=tokens,
            line_count=len(text.splitlines()),
            sections=real_sections,
            command_findings=cmd_findings,
            conflicts=conflicts,
            globs_checked=globs_checked,
            errors=errors,
            warnings=warnings,
        )
        if strict and not report.valid:
            raise AgentsMdValidationError(f"AGENTS.md invalid ({len(errors)} errors): {errors[0].message}")
        return report
