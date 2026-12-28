// Proxima — CLI Install/Uninstall IPC Handlers.
// Manages installation, uninstallation, and configuration of the command-line interface shim on the system.

const { ipcMain, app } = require('electron');
const fs = require('fs');
const path = require('path');

const POWERSHELL = path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');

// The folder is passed by env var, never as script text.
// Setting and clearing PROXIMA_PATH_REFRESH broadcasts WM_SETTINGCHANGE.
const PATH_SCRIPT = [
    "$d = $env:PROXIMA_BIN_DIR",
    "$k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')",
    "$p = [string]$k.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)",
    "$parts = @($p -split ';' | Where-Object { $_ -ne '' })",
    "$keep = @($parts | Where-Object { $_.TrimEnd('\\') -ne $d.TrimEnd('\\') })",
    "$next = if ($env:PROXIMA_PATH_ACTION -eq 'add') { $keep + $d } else { $keep }",
    "if (($next -join ';') -ne ($parts -join ';')) {",
    "  $k.SetValue('Path', ($next -join ';'), [Microsoft.Win32.RegistryValueKind]::ExpandString)",
    "  [Environment]::SetEnvironmentVariable('PROXIMA_PATH_REFRESH', '1', 'User')",
    "  [Environment]::SetEnvironmentVariable('PROXIMA_PATH_REFRESH', $null, 'User')",
    "}",
].join('; ');

function updateUserPath(binDir, action) {
    const { execFile } = require('child_process');
    return new Promise((resolve) => {
        execFile(POWERSHELL, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', PATH_SCRIPT], {
            windowsHide: true,
            timeout: 30000,
            env: { ...process.env, PROXIMA_BIN_DIR: binDir, PROXIMA_PATH_ACTION: action },
        }, (err) => resolve(err || null));
    });
}

// Code page 65001 (UTF-8) keeps non-ASCII paths working; the old code page is restored.
function windowsShim(nodeRunner, cliSource) {
    return [
        '@echo off',
        'setlocal',
        'for /f "tokens=2 delims=:." %%a in (\'chcp\') do set "_PROXIMA_CP=%%a"',
        'chcp 65001 >nul',
        'set "ELECTRON_RUN_AS_NODE=1"',
        `"${nodeRunner}" "${cliSource}" %*`,
        'set "_PROXIMA_RC=%ERRORLEVEL%"',
        'if defined _PROXIMA_CP chcp %_PROXIMA_CP% >nul',
        'exit /b %_PROXIMA_RC%',
        '',
    ].join('\r\n');
}

function registerCLIHandlers(deps) {

ipcMain.handle('install-cli', async () => {
    try {
        const os = require('os');

        const asarPath = path.join(app.getAppPath() + '.unpacked', 'cli', 'proxima-cli.cjs');
        const devPath = path.join(app.getAppPath(), 'cli', 'proxima-cli.cjs');
        const cliSource = fs.existsSync(asarPath) ? asarPath : devPath;

        const nodeRunner = process.execPath;
        const platform = os.platform();

        if (platform === 'win32') {
            const binDir = path.join(app.getPath('userData'), 'bin');
            fs.mkdirSync(binDir, { recursive: true });

            fs.writeFileSync(path.join(binDir, 'proxima.cmd'), windowsShim(nodeRunner, cliSource), 'utf8');

            const pathErr = await updateUserPath(binDir, 'add');

            if (pathErr) {
                return {
                    success: true,
                    path: binDir,
                    note: `CLI wrapper created, but updating PATH failed (${pathErr.message}). Add "${binDir}" to your PATH manually, then restart your terminal.`
                };
            }

            return { success: true, path: binDir };
        } else {
            const binDir = path.join(app.getPath('userData'), 'bin');
            fs.mkdirSync(binDir, { recursive: true });

            const shPath = path.join(binDir, 'proxima');
            fs.writeFileSync(shPath, `#!/bin/sh\nELECTRON_RUN_AS_NODE=1 exec "${nodeRunner}" "${cliSource}" "$@"\n`);
            fs.chmodSync(shPath, '755');

            const symlinkTarget = '/usr/local/bin/proxima';
            try {
                if (fs.existsSync(symlinkTarget)) fs.unlinkSync(symlinkTarget);
                fs.symlinkSync(shPath, symlinkTarget);
                return { success: true, path: symlinkTarget };
            } catch (e) {
                const homeDir = os.homedir();
                const shellRC = platform === 'darwin'
                    ? path.join(homeDir, '.zshrc')
                    : path.join(homeDir, '.bashrc');

                const exportLine = `export PATH="${binDir}:$PATH" # Proxima CLI`;
                try {
                    const rcContent = fs.existsSync(shellRC) ? fs.readFileSync(shellRC, 'utf-8') : '';
                    if (!rcContent.includes('# Proxima CLI')) {
                        fs.appendFileSync(shellRC, `\n${exportLine}\n`);
                    }
                } catch (e2) { }

                return { success: true, path: binDir, note: `Added to ${path.basename(shellRC)}. Restart terminal to use.` };
            }
        }
    } catch (err) {
        console.error('[CLI Install]', err.message);
        return { success: false, error: err.message };
    }
});

ipcMain.handle('is-cli-installed', () => {
    const os = require('os');
    const binDir = path.join(app.getPath('userData'), 'bin');

    if (os.platform() === 'win32') {
        return fs.existsSync(path.join(binDir, 'proxima.cmd'));
    } else {
        return fs.existsSync(path.join(binDir, 'proxima')) || fs.existsSync('/usr/local/bin/proxima');
    }
});

ipcMain.handle('uninstall-cli', async () => {
    try {
        const os = require('os');
        const binDir = path.join(app.getPath('userData'), 'bin');

        if (os.platform() === 'win32') {
            const cmdPath = path.join(binDir, 'proxima.cmd');
            if (fs.existsSync(cmdPath)) fs.unlinkSync(cmdPath);

            await updateUserPath(binDir, 'remove');
        } else {
            const shPath = path.join(binDir, 'proxima');
            if (fs.existsSync(shPath)) fs.unlinkSync(shPath);
            try { if (fs.existsSync('/usr/local/bin/proxima')) fs.unlinkSync('/usr/local/bin/proxima'); } catch (e) { }

            const homeDir = os.homedir();
            const shellRC = os.platform() === 'darwin'
                ? path.join(homeDir, '.zshrc')
                : path.join(homeDir, '.bashrc');
            try {
                if (fs.existsSync(shellRC)) {
                    let content = fs.readFileSync(shellRC, 'utf-8');
                    content = content.replace(/\nexport PATH="[^"]*" # Proxima CLI\n/g, '\n');
                    fs.writeFileSync(shellRC, content);
                }
            } catch (e) { }
        }

        return { success: true };
    } catch (err) {
        return { success: false, error: err.message };
    }
});

}

module.exports = { registerCLIHandlers };
