// Proxima — Secret Detection and Redaction.

const HIDDEN = '[REDACTED]';

// Matched on name words: DB_PASS, dbPassword, AUTH_TOKEN (not MAX_TOKENS).
const SECRET_WORDS = new Set(['password', 'passwd', 'pass', 'pwd', 'passphrase', 'secret', 'token',
    'apikey', 'credential', 'credentials', 'privatekey', 'accesskey', 'secretkey']);
const SECRET_PAIRS = new Set(['apikey', 'privatekey', 'accesskey', 'secretkey', 'clientsecret', 'authtoken',
    'accesstoken', 'refreshtoken', 'sessionkey', 'signingkey', 'encryptionkey', 'masterkey', 'accountkey']);
const PASSWORD_WORDS = new Set(['password', 'passwd', 'pass', 'pwd', 'passphrase', 'pin']);

function nameWords(name) {
    return String(name || '').replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
}

function isSecretName(name) {
    const words = nameWords(name);
    return words.some((w, i) => SECRET_WORDS.has(w) || (i + 1 < words.length && SECRET_PAIRS.has(w + words[i + 1])));
}

// False for references, placeholders, expressions, and small numbers under non-password names.
function looksLikeSecretValue(name, value) {
    const v = String(value || '').trim();
    if (!v || v === HIDDEN) return false;
    if (/^(\$\{?[A-Za-z_][\w]*\}?|%[A-Za-z_]\w*%|<[^>]*>|\*+|x{3,}|changeme|null|none|true|false|undefined)$/i.test(v)) return false;
    if (/[([{]/.test(v)) return false;
    if (/^[A-Za-z_$][\w$]*(\.[A-Za-z_$][\w$]*)+$/.test(v)) return false;
    if (/^\d{1,6}$/.test(v) && !nameWords(name).some((w) => PASSWORD_WORDS.has(w))) return false;
    return true;
}

// Each rule must hide only the secret value and keep the surrounding text.
const RULES = [
    {
        name: 'Private Key',
        pattern: /-----BEGIN ((?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?)-----[\s\S]*?-----END \1-----/g,
        replace: () => `-----BEGIN PRIVATE KEY-----\n${HIDDEN}\n-----END PRIVATE KEY-----`,
    },
    {
        name: 'Private Key',
        pattern: /-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----[^\n]*\n(?:[A-Za-z0-9+/=]{20,}\n?)+/g,
        replace: () => `-----BEGIN PRIVATE KEY-----\n${HIDDEN}\n`,
    },
    { name: 'AWS Access Key', pattern: /\b(?:AKIA|ASIA)[A-Z0-9]{16}\b/g },
    { name: 'AWS Secret Key', pattern: /(aws_secret_access_key\s*[=:]\s*["']?)[A-Za-z0-9/+=]{40}/gi, keep: 1 },
    { name: 'GitHub Token', pattern: /\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{22,}\b/g },
    { name: 'GitLab Token', pattern: /\bglpat-[A-Za-z0-9_-]{20,}\b/g },
    { name: 'Slack Token', pattern: /\bxox[bpors]-[A-Za-z0-9-]{10,}\b/g },
    { name: 'Slack Webhook', pattern: /https:\/\/hooks\.slack\.com\/services\/T[A-Z0-9]+\/B[A-Z0-9]+\/[A-Za-z0-9]+/g },
    { name: 'Google API Key', pattern: /\bAIza[A-Za-z0-9_-]{35}\b/g },
    { name: 'Anthropic Key', pattern: /\bsk-ant-[A-Za-z0-9_-]{20,}/g },
    { name: 'OpenAI Key', pattern: /\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{32,}/g },
    { name: 'Stripe Key', pattern: /\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{20,}\b/g },
    { name: 'NPM Token', pattern: /\bnpm_[A-Za-z0-9]{36}\b/g },
    { name: 'JWT Token', pattern: /\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g },
    {
        name: 'Database URL',
        pattern: /((?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|mariadb|redis|rediss|amqps?):\/\/[^\s:'"@/]+:)[^\s'"@]+(?=@)/gi,
        keep: 1,
    },
    { name: 'Bearer Token', pattern: /(\b[Bb]earer\s+)[A-Za-z0-9_\-/.+=]{20,}/g, keep: 1 },
    {
        name: 'Generic API Key',
        pattern: /(\b(?:api[_-]?key|apikey|api[_-]?secret|secret[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret)\b["']?\s*[:=]\s*["'])[A-Za-z0-9_\-/.+=]{16,}(?=["'])/gi,
        keep: 1,
    },
    {
        // NAME=value, NAME: value, export NAME="value" at line start (env, INI, YAML, TOML, code).
        name: 'Password or Secret Setting',
        pattern: /^(\s*(?:export\s+|set\s+)?["']?([A-Za-z_][\w.-]*)["']?\s*(?:=|:(?!:))[ \t]*)("[^"\n]*"|'[^'\n]*'|[^\s#;,'"][^\s#;,]*)/gm,
        replace: (match, head, key, value) => {
            const quoted = /^["']/.test(value);
            const inner = quoted ? value.slice(1, -1) : value;
            if (!isSecretName(key) || !looksLikeSecretValue(key, inner)) return null;
            return quoted ? `${head}${value[0]}${HIDDEN}${value[0]}` : `${head}${HIDDEN}`;
        },
    },
    {
        // "dbPassword": "value" anywhere on a line (JSON, JS objects).
        name: 'Password or Secret Setting',
        pattern: /((["'])([A-Za-z_][\w.-]*)\2\s*:\s*)(["'])([^"'\n]*)\4/g,
        replace: (match, head, q, key, vq, value) => {
            if (!isSecretName(key) || !looksLikeSecretValue(key, value)) return null;
            return `${head}${vq}${HIDDEN}${vq}`;
        },
    },
    {
        // Connection strings: Server=x;User Id=sa;Password=value;
        name: 'Connection String Password',
        pattern: /((?:^|[;\s"'])(?:password|pwd)\s*=\s*)([^;"'\n]+)(?=;|["']|$)/gim,
        replace: (match, head, value) => (looksLikeSecretValue('password', value) ? `${head}${HIDDEN}` : null),
    },
    {
        // URL query parameters: ?api_key=value&...
        name: 'Secret in URL',
        pattern: /([?&](?:api[_-]?key|apikey|key|access[_-]?token|token|auth|password|pwd|secret|signature|sig)=)([^&#\s"']+)/gi,
        replace: (match, head, value) => (looksLikeSecretValue('password', value) ? `${head}${HIDDEN}` : null),
    },
];

function apply(rule, text) {
    rule.pattern.lastIndex = 0;
    let count = 0;
    const out = text.replace(rule.pattern, (...args) => {
        if (rule.replace) {
            const replaced = rule.replace(...args);
            if (replaced === null || replaced === undefined) return args[0];
            count++;
            return replaced;
        }
        count++;
        return rule.keep ? `${args[rule.keep]}${HIDDEN}` : HIDDEN;
    });
    return { out, count };
}

export function findSecrets(text) {
    if (!text) return [];
    return redactSecrets(text).found;
}

export function redactSecrets(text) {
    if (!text) return { text: text || '', found: [], count: 0 };
    let out = text;
    let count = 0;
    const found = new Set();
    for (const rule of RULES) {
        const r = apply(rule, out);
        if (r.count > 0) {
            found.add(rule.name);
            count += r.count;
            out = r.out;
        }
    }
    return { text: out, found: [...found], count };
}

export { HIDDEN };
