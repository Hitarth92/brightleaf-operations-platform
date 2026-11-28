// Wait until the platform has imported everything the simulator replayed (287 files in the package).
export default async function () {
  const base = "http://127.0.0.1:8120";
  const end = Date.now() + 120_000;
  let n = 0, last = -1, stable = 0;
  while (Date.now() < end) {
    try { n = (await (await fetch(`${base}/api/imports?limit=1000`)).json()).length; } catch { n = 0; }
    stable = n === last && n >= 287 ? stable + 1 : 0; last = n;
    if (stable >= 3) return;
    await new Promise(r => setTimeout(r, 1000));
  }
  throw new Error(`platform only imported ${n} files in time`);
}
