// One clip from a picture in Google Flow (Veo), through the google-flow-browser-mcp tool that vidgen uses too.
//   FLOW_MCP_DIR=<the tool's folder> node flow_clip.mjs <job.json>
//   job: {prompt, start_frame, out_dir, model, duration, max_credits, project_url?}
// Prints "RESULT {json}": {ok, file, credits, project_url} or {ok:false, error, code}. Lines starting with "STEP " say what it is doing.
import fs from 'fs';
import path from 'path';
import { pathToFileURL } from 'url';

const TOOL = process.env.FLOW_MCP_DIR;
const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let page = null;
const projectUrl = () => (page && page.url().match(/^(.*\/project\/[^/?#]+)/) || [])[1] || null;
const done = async r => {
  const url = projectUrl();
  if (page) await page.close().catch(() => {}); // never leave our tab behind
  console.log('RESULT ' + JSON.stringify({ project_url: url, ...r }));
  process.exit(0);
};
const step = text => console.log('STEP ' + text);
const use = file => import(pathToFileURL(path.join(TOOL, 'src', file)).href);

try {
  process.chdir(TOOL); // it reads its settings from its own folder
  const { launchKiaraProfile, navigateToFlow } = await use('browser/launch-profile.js');
  const { setPage, getContext } = await use('browser/connect.js');
  const { ensureProjectInContext } = await use('navigation/project-navigator.js');
  const { attachReferenceImages, clearReferenceImages } = await use('navigation/reference-images.js');
  const { handleGenerateVideo } = await use('tools/generate-video.js');

  // Flow renames its models now and then; the tool only takes names from its own list
  const { get } = await use('utils/config.js');
  const known = get('videoModels', {});
  if (!known[job.model]) known[job.model] = job.model;

  step('Opening Google Flow');
  await launchKiaraProfile(false);
  page = await getContext().newPage(); // a tab of our own: another one may be in use
  // Flow never goes quiet on a slow line, so don't wait for that
  await page.goto(job.project_url || 'https://flow.google.com/', { waitUntil: 'domcontentloaded', timeout: 60000 });
  await page.waitForTimeout(5000);
  const nav = await navigateToFlow(page, true);
  if (!nav.authenticated) await done({ ok: false, code: 'SIGN_IN', error: 'Google Flow is not signed in. Sign in in the browser window that opened, then try again.' });
  setPage(page);
  await page.bringToFront();
  if (!page.url().includes('/project/')) await ensureProjectInContext(page, { forceNew: true });

  // Flow offers "Animate" only on a picture that is in the project, so the picture is uploaded first (free)
  const home = projectUrl();
  const buttons = async seconds => {
    let seen = 0;
    for (let k = 0; k < seconds && seen < 3; k++) { // they come and go while the page loads: they have to stay
      await page.waitForTimeout(1000);
      const there = await page.locator('button.settings-trigger-button').first().isVisible().catch(() => false)
        || await page.locator('button.animate-pill').count() > 0;
      seen = there ? seen + 1 : 0;
    }
    return seen >= 3;
  };
  const ready = async tries => { // a page loaded right after an upload can stay empty; the next load shows the picture
    for (let k = 0; k < tries; k++) {
      await page.goto(home, { waitUntil: 'domcontentloaded', timeout: 60000 });
      if (await buttons(14)) return true;
    }
    return false;
  };
  if (!(await ready(1))) {
    step('Uploading the picture to a new Flow project');
    await attachReferenceImages(page, [job.start_frame]);
    await clearReferenceImages(page);
    await buttons(40); // let the upload finish before leaving the page
    if (!(await ready(4))) await done({ ok: false, code: 'UNKNOWN_UI_CHANGE', error: 'Flow shows no "Animate" button on the uploaded picture. Its page may have changed.' });
  }

  step(`Flow is drawing the clip with ${job.model}`);
  fs.mkdirSync(job.out_dir, { recursive: true });
  const r = await handleGenerateVideo({
    prompt: job.prompt, start_frame: job.start_frame, ratio: '9:16', duration: job.duration, quantity: 1, model: job.model,
    auto_confirm: !job.dry, max_credits: job.max_credits, audio: false, output_folder: job.out_dir,
  });
  await done({ ok: job.dry || r.files?.length > 0, file: r.files?.[0], credits: r.credits, project_url: home });
} catch (e) {
  await done({ ok: false, code: e.code || null, error: String(e.message || e).slice(0, 500) });
}
