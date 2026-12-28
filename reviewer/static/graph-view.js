const goldenAngle = Math.PI * (3 - Math.sqrt(5));

export function placeInSpace(nodes) {
  const positions = new Map();
  const radius = Math.max(145, Math.sqrt(nodes.size) * 25);
  let index = 0;
  for (const id of nodes.keys()) {
    if (index === 0) {
      positions.set(id, { x: 0, y: 0, z: 0 });
    } else {
      // Even spacing on a sphere with a stable position for each node.
      const y = 1 - 2 * (index - 0.5) / (nodes.size - 1);
      const ring = Math.sqrt(1 - y * y);
      const angle = index * goldenAngle;
      const distance = radius * (0.88 + 0.12 * (index % 4) / 3);
      positions.set(id, {
        x: Math.cos(angle) * ring * distance,
        y: y * distance,
        z: Math.sin(angle) * ring * distance,
      });
    }
    index += 1;
  }
  return { positions, radius };
}

export function projectNodes(nodes, space, view) {
  const plane = view.mode === "2d";
  const cosYaw = Math.cos(view.yaw);
  const sinYaw = Math.sin(view.yaw);
  const cosPitch = Math.cos(view.pitch);
  const sinPitch = Math.sin(view.pitch);
  const distance = space.radius * 3.1;
  const projected = new Map();
  for (const node of nodes.values()) {
    if (plane) {
      projected.set(node.id, { ...node, depth: 0, perspective: 1 });
      continue;
    }
    const { x, y, z } = space.positions.get(node.id);
    const rotatedX = x * cosYaw - z * sinYaw;
    const rotatedZ = x * sinYaw + z * cosYaw;
    const rotatedY = y * cosPitch - rotatedZ * sinPitch;
    const depth = y * sinPitch + rotatedZ * cosPitch;
    const perspective = distance / (distance - depth);
    projected.set(node.id, {
      ...node, x: rotatedX * perspective, y: rotatedY * perspective,
      radius: node.radius * perspective, depth, perspective,
    });
  }
  return projected;
}
