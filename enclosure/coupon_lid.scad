// Test coupon 3: the fan stack of the lid, as the lid now prints (orient.py,
// FIXED): roof up, leaning 45 degrees along the plate. On 2026-11-15 the lid
// printed roof down came out with the stack and its fins unusable; here they
// should stand on their own at 45 degrees, with only a support or two under
// the lip of the top ring and under the collar ring inside. The coupon is the
// stack and its collar, cut 39.5 mm around the stack axis, front half only
// (the tilt is along x, so both halves print alike). About 22 ml.
rotate([0, 45, 0]) intersection() {
    import("stl/lid.stl");
    cylinder(r = 39.5, h = 100, $fn = 96);
    translate([-50, -50, -1]) cube([100, 51, 102]);
}
