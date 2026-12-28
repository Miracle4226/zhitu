const canvas = document.querySelector("#atlas-art");

if (canvas) {
  const points = [
    [0.5, 0.48, 22], [0.23, 0.29, 11], [0.37, 0.17, 7], [0.66, 0.19, 13],
    [0.77, 0.35, 8], [0.72, 0.69, 16], [0.37, 0.77, 12], [0.2, 0.59, 7],
    [0.47, 0.89, 5], [0.88, 0.56, 6], [0.64, 0.83, 7],
  ];
  const edges = [[0, 1], [0, 3], [0, 5], [0, 6], [1, 2], [1, 7], [2, 3], [3, 4],
    [4, 9], [5, 9], [5, 10], [6, 7], [6, 8], [8, 10], [5, 6]];
  const render = () => {
    const width = canvas.clientWidth;
    const height = canvas.clientHeight;
    const density = Math.min(window.devicePixelRatio, 2);
    canvas.width = width * density;
    canvas.height = height * density;
    const context = canvas.getContext("2d");
    context.scale(density, density);
    const px = (i) => points[i][0] * width;
    const py = (i) => points[i][1] * height;
    context.fillStyle = "#698475";
    for (let x = 18; x < width; x += 21) {
      for (let y = 17; y < height; y += 21) context.fillRect(x, y, 1, 1);
    }
    context.strokeStyle = "#91a893";
    for (const [a, b] of edges) {
      context.beginPath();
      context.moveTo(px(a), py(a));
      context.lineTo(px(b), py(b));
      context.stroke();
    }
    points.forEach((point, i) => {
      context.beginPath();
      context.arc(px(i), py(i), point[2], 0, Math.PI * 2);
      context.fillStyle = i === 0 ? "#e5efd3" : i % 3 === 0 ? "#a9bc91" : "#789983";
      context.fill();
      if (i === 0) {
        context.beginPath();
        context.arc(px(i), py(i), point[2] + 10, 0, Math.PI * 2);
        context.strokeStyle = "#b5c5a5";
        context.stroke();
      }
    });
  };
  new ResizeObserver(render).observe(canvas);
}
