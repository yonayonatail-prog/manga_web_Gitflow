import fs from 'fs';

const masterPath = 'master/script.json';
const master = JSON.parse(fs.readFileSync(masterPath, 'utf8'));

const mapping = {
  // Page 8 (page_008)
  p007_01: '/assets/ep01_p007_01.png',
  p007_02: '/assets/ep01_p007_02.png',
  p007_03: '/assets/ep01_p007_03.png',
  p007_04: '/assets/ep01_p007_05.png',
  p007_05: '/assets/ep01_p007_04.png',

  // Page 9 (page_009)
  p008_01: '/assets/ep01_p008_01.png',
  p008_02: '/assets/ep01_p008_02.png',
  p008_03: '/assets/ep01_p008_03.png',
  p008_04: '/assets/ep01_p008_04.png',

  // Page 10 (page_010)
  p008b_01: '/assets/ep01_p008_04.png',
  p008b_02: '/assets/ep01_p008_05.png',
  p008b_03: '/assets/ep01_p008_05.png',
  p008b_04: '/assets/ep01_p008_06.png',

  // Page 11 (page_011)
  p009_01: '/assets/ep01_p009_01.png',
  p009_02: '/assets/ep01_p009_02.png',
  p009_03: '/assets/ep01_p009_03.png',
  p009_04: '/assets/ep01_p009_04.png',
  p009_05: '/assets/ep01_p009_05.png',
};

let updated = 0;
for (const page of master.pages) {
  for (const panel of page.panels) {
    if (mapping[panel.id]) {
      panel.background = {
        type: 'image',
        file: mapping[panel.id],
        composite: true,
        ...(panel.background?.prompt ? { prompt: panel.background.prompt } : {}),
      };
      updated++;
    }
  }
}

fs.writeFileSync(masterPath, JSON.stringify(master, null, 2), 'utf8');
console.log(`Updated ${updated} panels with composite background assets.`);
