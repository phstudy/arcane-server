// Array.prototype.sort as the original engine's interpreter (Duktape) does it: quicksort with a random pivot
// (duk__array_qsort, same algorithm in Duktape 1.8 and 2.7). V8's sort is stable and Duktape's is not, so elements that
// compare equal (and the script sorts by ties often) come out in a different order, which changes targets and effects.
// The pivots come from __dukSortRandom, kept apart from the script's Math.random so sorting does not shift its draws.
// Plain ES5: the same text runs inside the original engine and in V8.
;(function () {
  var G = Function("return this")();
  function cmp(a, i, j, fn) {
    if (i === j) return 0;
    var h1 = i in a, h2 = j in a;
    if (!h1) return h2 ? 1 : 0;
    if (!h2) return -1;
    var x = a[i], y = a[j];
    if (x === undefined) return y === undefined ? 0 : 1;
    if (y === undefined) return -1;
    if (fn !== undefined) { var d = +fn(x, y); return d < 0 ? -1 : (d > 0 ? 1 : 0); }
    var s1 = String(x), s2 = String(y);
    return s1 < s2 ? -1 : (s1 > s2 ? 1 : 0);
  }
  function swap(a, l, r) {
    if (l === r) return;
    var hl = l in a, hr = r in a, vl = a[l], vr = a[r];
    if (hr) a[l] = vr; else delete a[l];
    if (hl) a[r] = vl; else delete a[r];
  }
  function qsort(a, lo, hi, fn) {
    if (hi - lo < 1) return;
    var p = lo + Math.floor(G.__dukSortRandom() * (hi - lo + 1));
    swap(a, p, lo);
    p = lo;
    var l = lo + 1, r = hi;
    for (;;) {
      while (l < hi && cmp(a, l, p, fn) < 0) l++;
      while (r > lo && cmp(a, p, r, fn) < 0) r--;
      if (l >= r) break;
      swap(a, l, r);
      l++;
      r--;
    }
    swap(a, lo, r);
    qsort(a, lo, r - 1, fn);
    qsort(a, r + 1, hi, fn);
  }
  Object.defineProperty(Array.prototype, "sort", {
    value: function sort(fn) {
      var a = Object(this), len = a.length >>> 0;
      if (len > 0) qsort(a, 0, len - 1, fn);
      return a;
    },
    writable: true, configurable: true, enumerable: false
  });
})();
