export interface Ellipse2D {
  major: number;
  minor: number;
  angle: number; // Counter-clockwise radians from +East toward +North
}

/**
 * Compute 1-sigma major/minor radii and orientation of the East/North marginal
 * 2x2 covariance [[xx, xy], [xy, yy]] from the 6-element position upper triangle
 * [xx, xy, xz, yy, yz, zz].
 */
export function ellipse2d(cov: ArrayLike<number>): Ellipse2D {
  const xx = cov[0],
    xy = cov[1],
    yy = cov[3];
  const trace = xx + yy;
  const diff = xx - yy;
  const disc = Math.hypot(diff, 2 * xy);
  const major = Math.sqrt(Math.max(0, 0.5 * (trace + disc)));
  // The smaller eigenvalue disappears in trace - disc for very elongated tracks.
  const minor = major ? Math.sqrt(Math.max(0, xx * yy - xy * xy)) / major : 0;
  const angle = 0.5 * Math.atan2(2 * xy, diff);
  return { major, minor, angle };
}
