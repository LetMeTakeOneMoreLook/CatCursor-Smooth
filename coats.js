'use strict';
// Extra cat coats registered onto the original CatRig palette table.
// CatRig.COATS entries are plain palette objects consumed by the official
// cat.js renderer: fur / rim / stripe / eye / lid / pupil / spin / mouth.
// Adding entries here keeps the original artwork, gait and animation clips
// untouched - only the paint colours differ.
(function () {
  const COATS = CatRig.COATS;
  const base = {
    animal: 'cat',
    stripe: null
  };
  const extra = {
    tabby: Object.assign({}, base, {
      label: '狸花猫', name: 'Chinese tabby',
      fur: '#AB8455', rim: '#5C3F1F', stripe: '#573B1B',
      eye: '#B5D86A', lid: '#3A2A12', pupil: '#13100A',
      mouth: '#6E2230', spin: [[255, 255, 255], [165, 118, 62]]
    }),
    silver: Object.assign({}, base, {
      label: '美短银虎斑', name: 'Silver tabby',
      fur: '#C9CDD3', rim: '#737985', stripe: '#565C68',
      eye: '#A8D26B', lid: '#39434D', pupil: '#171B21',
      mouth: '#7A2C3A', spin: [[255, 255, 255], [138, 146, 158]]
    }),
    blue: Object.assign({}, base, {
      label: '英短蓝猫', name: 'British blue',
      fur: '#8A96A8', rim: '#4C5667',
      eye: '#F0B347', lid: '#38424F', pupil: '#12161D',
      mouth: '#7C3340', spin: [[255, 255, 255], [120, 132, 150]]
    }),
    white: Object.assign({}, base, {
      label: '白猫', name: 'White cat',
      fur: '#F4F0E8', rim: '#A79F94',
      eye: '#9CC8E8', lid: '#6B655C', pupil: '#1A2430',
      mouth: '#D98A92', spin: [[255, 255, 255], [210, 205, 196]]
    }),
    siamese: Object.assign({}, base, {
      label: '暹罗猫', name: 'Siamese',
      fur: '#EFE2C8', rim: '#4E3826', stripe: '#A9855A',
      eye: '#8FC4F0', lid: '#4A3526', pupil: '#10151C',
      mouth: '#7A3644', spin: [[255, 255, 255], [176, 148, 112]]
    }),
    golden: Object.assign({}, base, {
      label: '金渐层', name: 'Golden shaded',
      fur: '#E7B978', rim: '#9A6A30', stripe: '#C0853F',
      eye: '#A8D06B', lid: '#6B4A1F', pupil: '#1A130A',
      mouth: '#7C2E3A', spin: [[255, 255, 255], [200, 150, 80]]
    })
  };
  for (const key of Object.keys(extra)) COATS[key] = extra[key];
})();
