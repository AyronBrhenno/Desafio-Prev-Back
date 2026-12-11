// Instala apenas workflows desta funcionalidade. Nenhum segredo é escrito no repositório.
import fs from 'node:fs';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
const pasta = '/workflows/ai';
const arquivos = fs.readdirSync(pasta).filter(n => n.endsWith('.json')).sort();
const conteudo = arquivos.map(n => fs.readFileSync(`${pasta}/${n}`, 'utf8'));
const chave = process.env.MTPREV_OPENAI_KEY || '';
const hash = crypto.createHash('sha256').update(conteudo.join('') + chave).digest('hex');
const marcador = '/home/node/.n8n/mtprev-ai-bootstrap.sha256';
if (fs.existsSync(marcador) && fs.readFileSync(marcador, 'utf8') === hash) {
  console.log('MTPREV.AI: workflows já instalados.');
} else {
  function executar(args, sensivel = false) {
    const r = spawnSync('n8n', args, { encoding: 'utf8', env: process.env, maxBuffer: 8 * 1024 * 1024 });
    if (r.status !== 0) { console.error(sensivel ? 'Falha ao configurar credencial do modelo.' : (r.stderr || r.stdout).slice(-3000)); process.exit(r.status || 1); }
  }
  if (chave) {
    const temporario = '/tmp/mtprev-ai-credentials.json';
    fs.writeFileSync(temporario, JSON.stringify([{ id: 'mtprevAiOpenAi', name: 'MTPREV.AI OpenAI', type: 'openAiApi', data: { apiKey: chave } }]), { mode: 0o600 });
    try { executar(['import:credentials', `--input=${temporario}`], true); }
    finally { fs.rmSync(temporario, { force: true }); }
  }
  executar(['import:workflow', '--separate', `--input=${pasta}`]);
  for (const texto of conteudo) executar(['publish:workflow', `--id=${JSON.parse(texto).id}`]);
  fs.writeFileSync(marcador, hash, { mode: 0o600 });
  console.log(`MTPREV.AI: ${arquivos.length} workflows importados e publicados.`);
}
