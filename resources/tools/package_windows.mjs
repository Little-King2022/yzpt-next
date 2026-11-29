import { cp, mkdir, mkdtemp, readFile, readdir, realpath, writeFile } from 'node:fs/promises'
import { createReadStream, existsSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { spawnSync } from 'node:child_process'
import { basename, dirname, join, resolve } from 'node:path'
import { homedir } from 'node:os'

const root = resolve(import.meta.dirname, '../..')
const desktop = join(root, 'apps/desktop')
const appIcon = join(desktop, 'resources/app-icon.ico')
if (process.platform !== 'win32' || process.arch !== 'x64') {
  throw new Error('Windows x64 is required to create the installer')
}
function run(command, args, options = {}) {
  const result = spawnSync(command, args, { cwd: root, stdio: 'inherit', ...options })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`${command} failed with exit code ${result.status}`)
  return result
}
async function sha256(path) {
  const hash = createHash('sha256')
  for await (const chunk of createReadStream(path)) hash.update(chunk)
  return hash.digest('hex')
}

const models = join(root, 'resources/models')
for (const entry of await readdir(models, { withFileTypes: true })) {
  if (!entry.isDirectory()) continue
  const folder = join(models, entry.name)
  const manifest = JSON.parse(await readFile(join(folder, 'model.json'), 'utf8'))
  if (basename(manifest.file) !== manifest.file || (await sha256(join(folder, manifest.file))) !== manifest.sha256) {
    throw new Error(`Model checksum mismatch: ${entry.name}`)
  }
}
const asrModel = join(process.env.YZPT_CONFIG || join(process.env.APPDATA || join(homedir(), 'AppData/Roaming'), 'YZPT'), 'models/asr/sense-voice-small')
let includeAsr = false
if (existsSync(join(asrModel, 'model.json'))) {
  const manifest = JSON.parse(await readFile(join(asrModel, 'model.json'), 'utf8'))
  for (const name of ['model.int8.onnx', 'tokens.txt']) {
    if (!manifest.files?.[name] || (await sha256(join(asrModel, name))) !== manifest.files[name])
      throw new Error(`Speech model checksum mismatch: ${name}`)
  }
  includeAsr = true
} else {
  console.warn('Speech model not installed; installer will not include dictation model')
}
const artifacts = join(root, 'artifacts')
await mkdir(artifacts, { recursive: true })
const stage = await mkdtemp(join(artifacts, 'package-win-'))
const output = join(stage, 'installer')
const pythonDir = join(stage, 'python')
const appDir = join(stage, 'app')
const found = spawnSync('uv', ['python', 'find', '3.11'], { cwd: root, encoding: 'utf8' })
if (found.error || found.status !== 0) throw new Error('Python 3.11 not found; install it with uv')
const sourcePython = dirname(await realpath(found.stdout.trim()))
await cp(sourcePython, pythonDir, {
  recursive: true,
  filter: (source) => !['site-packages', '__pycache__'].includes(basename(source)),
})
const requirements = join(stage, 'requirements.txt')
run('uv', ['export', '--quiet', '--project', 'backend', '--frozen', '--no-dev', '--no-emit-project', '-o', requirements])
run('uv', ['pip', 'install', '--python', join(pythonDir, 'python.exe'), '--target', join(pythonDir, 'Lib/site-packages'), '--requirement', requirements])
const runtimeSmoke = join(stage, 'runtime_smoke.py')
await writeFile(runtimeSmoke, [
  'import fastapi, uvicorn, rasterio, geopandas, onnxruntime',
  'import scipy, docx',
  'import laspy, lazrs',
  'from pydantic_ai import Agent',
  'from pydantic_ai.ui.vercel_ai import VercelAIAdapter',
  'from pydantic_ai_harness import Planning, Skills, StepPersistence',
  'from mcp.server.mcpserver import MCPServer',
  'print("Python runtime OK")',
].join('\n'))
run(join(pythonDir, 'python.exe'), [runtimeSmoke], { env: { ...process.env, PYTHONUTF8: '1' } })
run(process.execPath, [join(desktop, 'node_modules/electron-vite/bin/electron-vite.js'), 'build'], { cwd: desktop })
await mkdir(join(appDir, 'node_modules'), { recursive: true })
await cp(join(desktop, 'out'), join(appDir, 'out'), { recursive: true })
await cp(await realpath(join(desktop, 'node_modules/electron-log')), join(appDir, 'node_modules/electron-log'), { recursive: true })
const desktopPackage = JSON.parse(await readFile(join(desktop, 'package.json'), 'utf8'))
const demoData = join(root, 'resources/demo/yancheng-v1')
await writeFile(join(appDir, 'package.json'), JSON.stringify({
  name: desktopPackage.name,
  version: desktopPackage.version,
  type: 'module',
  main: desktopPackage.main,
  dependencies: { 'electron-log': desktopPackage.dependencies['electron-log'] },
}, null, 2))
const config = {
  appId: 'org.yzpt.desktop',
  productName: '育种表型信息筛选平台',
  electronVersion: desktopPackage.devDependencies.electron,
  npmRebuild: false,
  directories: { output },
  files: ['out/**/*', 'package.json'],
  extraResources: [
    { from: appIcon, to: 'app-icon.ico' },
    { from: pythonDir, to: 'python' },
    { from: join(root, 'backend/app'), to: 'backend/app', filter: ['**/*', '!**/__pycache__/**', '!**/*.pyc'] },
    { from: join(root, 'backend/algorithms'), to: 'backend/algorithms', filter: ['**/*', '!**/__pycache__/**', '!**/*.pyc'] },
    { from: join(root, 'resources/seed'), to: 'resources/seed' },
    { from: join(root, 'resources/agent-skills'), to: 'resources/agent-skills' },
    { from: join(root, 'resources/openui'), to: 'resources/openui' },
    { from: join(root, 'resources/runtimes'), to: 'resources/runtimes' },
    { from: join(root, 'resources/examples'), to: 'resources/examples' },
    { from: models, to: 'resources/models' },
    ...(includeAsr ? [{ from: asrModel, to: 'resources/models/asr/sense-voice-small' }] : []),
    ...(existsSync(join(demoData, 'demo-manifest.json'))
      ? [{ from: demoData, to: 'resources/demo/yancheng-v1', filter: ['**/*', '!**/cache/**', '!**/job-publication/**', '!**/*.db-wal', '!**/*.db-shm'] }]
      : []),
  ],
  win: {
    target: [{ target: 'nsis', arch: ['x64'] }],
    icon: appIcon,
    signExts: ['!.exe'],
  },
  nsis: {
    oneClick: false,
    perMachine: false,
    allowElevation: true,
    allowToChangeInstallationDirectory: true,
    deleteAppDataOnUninstall: false,
    installerIcon: appIcon,
    uninstallerIcon: appIcon,
  },
}
const configPath = join(stage, 'builder.json')
await writeFile(configPath, JSON.stringify(config, null, 2))
run(process.execPath, [join(desktop, 'node_modules/electron-builder/cli.js'), '--win', 'nsis', '--x64', '--config', configPath], {
  cwd: appDir,
  env: { ...process.env, npm_config_user_agent: 'npm' },
})
const installers = (await readdir(output)).filter((name) => name.endsWith('.exe'))
if (installers.length !== 1) throw new Error('Expected exactly one installer')
const installer = join(output, installers[0])
await writeFile(join(output, 'SHA256SUMS.txt'), `${await sha256(installer)}  ${installers[0]}\n`)
console.log(`Installer: ${installer}`)
