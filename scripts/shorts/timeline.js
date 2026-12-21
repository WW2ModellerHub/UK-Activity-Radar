// When each thing happens in a story Short, in seconds: the same table draws
// the picture (story.html) and lays the sounds (story.js), so a whoosh always
// lands on the dive and a tick on each second of the countdown.
//
//   long   24.5 s: hook, dive, the first card, a pan to the second place, the
//          second card, back out to Britain, the end card.
//   quick  13 s: the same story with no end card. The answer stays up to the
//          last frame, which fades into the first (the question), so the loop
//          asks again.
//
// [a, b] is a change from a to b; 99 is never (it stays as it is to the end).
(function (root) {
  const NEVER = [99, 100];
  const TIMELINES = {
    long: {
      seconds: 24.5,
      dive: [3.2, 8.2], hookOut: [5.4, 6.0], liftUp: [6.2, 8.4], liftDown: [20.2, 22.6],
      tagIn: [6.8, 7.4], tagOut: [20.0, 20.4], route: [7.5, 11.5], placesIn: [8.0, 8.6], placesOut: [19.4, 19.9],
      card0In: [8.2, 8.8], card0Out: [12.2, 12.7], pan: [12.6, 15], markIn: [12.6, 13.4], markOut: [20.2, 20.8],
      card1In: [13.2, 13.9], card1Out: [20.0, 20.5], out: [20.2, 23], dim: [20.6, 21.6], endIn: [21.0, 21.7],
    },
    quick: {
      seconds: 13,
      dive: [1.8, 4.4], hookOut: [3.0, 3.5], liftUp: [3.4, 4.6], liftDown: NEVER,
      tagIn: [4.0, 4.4], tagOut: NEVER, route: [4.2, 6.6], placesIn: [4.3, 4.8], placesOut: NEVER,
      card0In: [4.4, 4.9], card0Out: [6.9, 7.3], pan: [7.0, 8.3], markIn: [7.0, 7.6], markOut: NEVER,
      card1In: [7.4, 8.0], card1Out: NEVER, out: NEVER, dim: NEVER, endIn: NEVER,
    },
  };
  // When the answer to a question hook lands: as the card that holds it comes in.
  const revealAt = (tl, card) => tl[card === 0 ? 'card0In' : 'card1In'][0];
  // One tick for each whole second left before the answer, the last a second before it.
  const ticks = (tl, card) => {
    const at = revealAt(tl, card), out = [];
    for (let k = Math.floor(at); k >= 1; k -= 1) out.push(+(at - k).toFixed(3));
    return out;
  };
  const api = { TIMELINES, revealAt, ticks };
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(root, api);
}(typeof window !== 'undefined' ? window : globalThis));
