'use strict';

async function probe() {
  const [playwrightModule, executablePath] = process.argv.slice(2);
  const {chromium} = require(playwrightModule);
  const browser = await chromium.launch({
    executablePath, headless: true, chromiumSandbox: true,
    args: ['--disable-dev-shm-usage'], timeout: 15000,
  });
  await browser.close();
  process.stdout.write('closed');
}

probe().catch(error => {
  process.stderr.write(String(error.message || error));
  process.exitCode = 1;
});
