// 시뮬레이션용: V1 서버(node)의 시계를 SIM_CLOCK_FILE에 적힌 시각(ms)으로 바꿔요. node -r ./fakeclock.js server.js
const fs = require('fs');
const FILE = process.env.SIM_CLOCK_FILE;
const Real = Date;
function now() { try { return Number(fs.readFileSync(FILE, 'utf8')) || Real.now(); } catch { return Real.now(); } }
class SimDate extends Real {
  constructor(...a) { if (a.length) super(...a); else super(now()); }
  static now() { return now(); }
}
global.Date = SimDate;
