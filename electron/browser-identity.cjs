// Proxima — Browser Identity.

'use strict';

// Firefox releases at least every four weeks, so the version is counted from a known release.
const FIREFOX_KNOWN = { version: 135, date: Date.UTC(2025, 1, 4) };
const FOUR_WEEKS_MS = 28 * 24 * 60 * 60 * 1000;

function firefoxVersion(now = Date.now()) {
    const steps = Math.floor((Number(now) - FIREFOX_KNOWN.date) / FOUR_WEEKS_MS);
    return FIREFOX_KNOWN.version + (Number.isFinite(steps) && steps > 0 ? steps : 0);
}

// The GREASE brand and the entry order vary with the major version, as in Chromium.
const GREASE_CHARS = [' ', '(', ':', '-', '.', '/', ')', ';', '=', '?', '_'];
const GREASE_VERSIONS = ['8', '99', '24'];
const ORDERS = [[0, 1, 2], [0, 2, 1], [1, 0, 2], [1, 2, 0], [2, 0, 1], [2, 1, 0]];

function chromeBrands(chromeVersion) {
    const full = String(chromeVersion);
    const major = parseInt(full, 10) || 130;
    const grease = `Not${GREASE_CHARS[major % 11]}A${GREASE_CHARS[(major + 1) % 11]}Brand`;
    const greaseVersion = GREASE_VERSIONS[major % 3];
    const order = ORDERS[major % 6];
    const brands = [];
    const fullVersionList = [];
    brands[order[0]] = { brand: grease, version: greaseVersion };
    brands[order[1]] = { brand: 'Chromium', version: String(major) };
    brands[order[2]] = { brand: 'Google Chrome', version: String(major) };
    fullVersionList[order[0]] = { brand: grease, version: `${greaseVersion}.0.0.0` };
    fullVersionList[order[1]] = { brand: 'Chromium', version: full };
    fullVersionList[order[2]] = { brand: 'Google Chrome', version: full };
    return { brands, fullVersionList };
}

function brandHeader(list) {
    return list.map((b) => `"${b.brand}";v="${b.version}"`).join(', ');
}

// Used only when WebGL renders in software, which bot checks flag.
const WEBGL = {
    windows: { vendor: 'Google Inc. (NVIDIA)', renderer: 'ANGLE (NVIDIA, NVIDIA GeForce GTX 1650 Direct3D11 vs_5_0 ps_5_0, D3D11)' },
    mac: { vendor: 'Google Inc. (Apple)', renderer: 'ANGLE (Apple, ANGLE Metal Renderer: Apple M1, Unspecified Version)' },
    linux: { vendor: 'Google Inc. (Intel)', renderer: 'ANGLE (Intel, Mesa Intel(R) UHD Graphics 620 (KBL GT2), OpenGL 4.6)' },
};

function browserIdentity(opts = {}) {
    const platform = opts.platform || process.platform;
    const arch = opts.arch || (platform === process.platform ? process.arch : 'x64');
    const chromeVersion = String(opts.chromeVersion || (process.versions && process.versions.chrome) || '130.0.6723.191');
    const firefox = firefoxVersion(opts.now === undefined ? Date.now() : opts.now);
    const { brands, fullVersionList } = chromeBrands(chromeVersion);

    let system;
    if (platform === 'darwin') {
        system = {
            chromeOs: 'Macintosh; Intel Mac OS X 10_15_7',
            firefoxOs: 'Macintosh; Intel Mac OS X 10.15',
            name: 'macOS',
            navigatorPlatform: null,
            highEntropy: null,
            webgl: WEBGL.mac,
        };
    } else if (platform === 'linux') {
        system = {
            chromeOs: 'X11; Linux x86_64',
            firefoxOs: arch === 'arm64' ? 'X11; Linux aarch64' : 'X11; Linux x86_64',
            name: 'Linux',
            navigatorPlatform: null,
            highEntropy: null,
            webgl: WEBGL.linux,
        };
    } else {
        system = {
            chromeOs: 'Windows NT 10.0; Win64; x64',
            firefoxOs: 'Windows NT 10.0; Win64; x64',
            name: 'Windows',
            navigatorPlatform: 'Win32',
            highEntropy: { platformVersion: '15.0.0', architecture: 'x86', bitness: '64', model: '', wow64: false },
            webgl: WEBGL.windows,
        };
    }

    const fullList = brandHeader(fullVersionList);
    const set = {
        'sec-ch-ua': brandHeader(brands),
        'sec-ch-ua-mobile': '?0',
        'sec-ch-ua-platform': `"${system.name}"`,
    };
    if (system.highEntropy) {
        const h = system.highEntropy;
        set['sec-ch-ua-platform-version'] = `"${h.platformVersion}"`;
        set['sec-ch-ua-full-version-list'] = fullList;
        set['sec-ch-ua-arch'] = `"${h.architecture}"`;
        set['sec-ch-ua-bitness'] = `"${h.bitness}"`;
        set['sec-ch-ua-wow64'] = h.wow64 ? '?1' : '?0';
        set['sec-ch-ua-model'] = `"${h.model}"`;
    }

    return {
        chromeVersion,
        chromeUserAgent: `Mozilla/5.0 (${system.chromeOs}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/${chromeVersion} Safari/537.36`,
        firefoxUserAgent: `Mozilla/5.0 (${system.firefoxOs}; rv:${firefox}.0) Gecko/20100101 Firefox/${firefox}.0`,
        platform: system.name,
        navigatorPlatform: system.navigatorPlatform,
        highEntropy: system.highEntropy,
        brands,
        fullVersionList,
        webgl: system.webgl,
        headers: {
            set,
            // Chromium sends this hint only when a site requests it via Accept-CH.
            replaceIfSent: { 'sec-ch-ua-full-version-list': fullList },
        },
    };
}

function putHeader(headers, name, value) {
    for (const key of Object.keys(headers)) {
        if (key !== name && key.toLowerCase() === name) delete headers[key];
    }
    headers[name] = value;
}

function applyClientHints(headers, identity) {
    const sent = new Set(Object.keys(headers).map((k) => k.toLowerCase()));
    for (const [name, value] of Object.entries(identity.headers.set)) putHeader(headers, name, value);
    for (const [name, value] of Object.entries(identity.headers.replaceIfSent)) {
        if (sent.has(name) && !(name in identity.headers.set)) putHeader(headers, name, value);
    }
    return headers;
}

module.exports = { browserIdentity, applyClientHints, chromeBrands, firefoxVersion, brandHeader };
