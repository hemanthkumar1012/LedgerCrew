// The 3D desk. Every object stands for one part of the workflow, and moves only when that part
// of the real case did something. No picture files: everything is drawn here.

import {
  AmbientLight, BoxGeometry, CanvasTexture, CatmullRomCurve3, CircleGeometry, CylinderGeometry,
  DirectionalLight, Group, LatheGeometry, Mesh, MeshBasicMaterial, MeshStandardMaterial,
  PerspectiveCamera, PlaneGeometry, Quaternion, Raycaster, Scene, ShadowMaterial, Shape,
  ExtrudeGeometry, SRGBColorSpace,
  TorusGeometry, TubeGeometry, Vector2, Vector3, WebGLRenderer,
} from "three";
import { marksOf } from "./progress.js";

const GREEN = "#214a36", INK = "#18352a", RULE = "#b3cbb6", PENCIL = "#c0202b";
const WIDE = 1024; // texture pixels across a sheet
const SHEET = 2.5; // size of the invoice in the scene
const UP = new Vector3(0, 1, 0);
const FLAT = new Quaternion().setFromAxisAngle(new Vector3(1, 0, 0), -Math.PI / 2);
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const smooth = (x) => ((x = clamp(x)), x * x * (3 - 2 * x));
const turned = (angle) => new Quaternion().setFromAxisAngle(UP, angle).multiply(FLAT);

// Seconds that a part needs to be understood. Real work that takes longer goes on longer.
function lengthOf(beat, marks) {
  return {
    tray: 0.5, read: 2.2, check: 2.6, rules: 0.7 + marks * 0.8, ask: 0.9, answered: 0.7, stamp: 1.5,
  }[beat.kind];
}

/** Camera angles in radians: how high above the desk, and how far to the side. */
const ANGLES = { follow: [1.17, 0], top: [1.53, 0], side: [0.66, 0.5] };

export class Desk {
  /** `labels` are page elements by object name. They are moved along with the objects. */
  constructor(canvas, { text, labels, onBeat, onRaise }) {
    this.labels = labels;
    this.view = "follow";
    this.drag = new Vector2(); // turned by hand: sideways, up
    this.hold = false;
    this.asked = null;
    this.bend = 0;
    this.shake = 0;
    this.onBeat = onBeat;
    this.onRaise = onRaise;
    this.renderer = new WebGLRenderer({ canvas, alpha: true, antialias: true });
    this.renderer.shadowMap.enabled = true;
    this.scene = new Scene();
    this.camera = new PerspectiveCamera(30, 1, 0.1, 60);
    this.beats = [];
    this.at = -1;
    this.t = 0;
    this.raised = false;
    this.still = false;
    this.visible = true;
    this.moved = 0;
    this.marks = [];
    this.shown = "";
    this.light();
    this.makeInvoice(text);
    this.makeOrder();
    this.makeFolder();
    this.makeLens();
    this.makePencil();
    this.makeStamp();
    this.makeTray();
    this.makeMat();
    this.objects = { reader: this.lens, matcher: this.order, risk: this.folder, rules: this.pencil,
      stamp: this.stamp, invoice: this.invoice };
    this.threads = new Group();
    this.scene.add(this.threads);
  }

  // ---- things on the desk

  light() {
    this.scene.add(new AmbientLight("#eef5ee", 2.1));
    const lamp = new DirectionalLight("#fff8ea", 1.75);
    lamp.position.set(-3.5, 8, 2.5);
    lamp.castShadow = true;
    lamp.shadow.mapSize.set(2048, 2048);
    lamp.shadow.radius = 5;
    lamp.shadow.bias = -0.0005;
    lamp.shadow.normalBias = 0.02;
    Object.assign(lamp.shadow.camera, { left: -6, right: 6, top: 6, bottom: -6, far: 20 });
    this.scene.add(lamp);
    // Only the shadow is drawn, so the page itself is the top of the desk.
    const top = new Mesh(new PlaneGeometry(40, 40), new ShadowMaterial({ color: INK, opacity: 0.32 }));
    top.quaternion.copy(FLAT);
    top.receiveShadow = true;
    this.scene.add(top);
  }

  solid(geometry, color, options) {
    const mesh = new Mesh(geometry, new MeshStandardMaterial({ color, roughness: 0.6, ...options }));
    mesh.castShadow = true;
    return mesh;
  }

  /** A sheet of paper with its own drawing area. */
  sheet(width, height, curl = 0.05) {
    const canvas = document.createElement("canvas");
    canvas.width = WIDE;
    canvas.height = Math.round((WIDE * height) / width);
    const texture = new CanvasTexture(canvas);
    texture.colorSpace = SRGBColorSpace;
    texture.anisotropy = this.renderer.capabilities.getMaxAnisotropy();
    const geometry = new PlaneGeometry(width, height, 20, 20);
    const place = geometry.attributes.position;
    for (let i = 0; i < place.count; i++) {
      // The lower right corner stands up a little.
      const corner = clamp(place.getX(i) / width - place.getY(i) / height);
      place.setZ(i, corner ** 3 * curl);
    }
    geometry.computeVertexNormals();
    const mesh = this.solid(geometry, "#ffffff", { map: texture, roughness: 1, side: 2 });
    mesh.receiveShadow = true;
    mesh.userData = { canvas, texture, width, height };
    this.scene.add(mesh);
    return mesh;
  }

  makeInvoice(text) {
    const lines = text.replaceAll("\t", "  ").trimEnd().split("\n");
    const columns = Math.max(40, ...lines.map((l) => l.length));
    const wide = Math.min(columns, 90);
    const size = (WIDE - 175) / (wide * 0.6);
    const step = size * 1.55;
    const height = Math.min(1500, Math.max(900, lines.length * step + 130));
    this.paper = { lines, size, step, top: 75, room: Math.floor((height - 110) / step) };
    this.invoice = this.sheet(SHEET, (SHEET * height) / WIDE, 0.09);
    this.drawInvoice();
  }

  /** Middle height of a line of text, in texture pixels. */
  lineAt(line) {
    return this.paper.top + (line + 0.5) * this.paper.step;
  }

  drawInvoice() {
    const { canvas, texture } = this.invoice.userData;
    const { lines, size, step, top, room } = this.paper;
    const c = canvas.getContext("2d");
    c.fillStyle = "#fff";
    c.fillRect(0, 0, canvas.width, canvas.height);
    c.fillStyle = INK;
    c.textBaseline = "middle";
    c.font = `${size}px ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace`;
    lines.slice(0, room).forEach((line, i) => c.fillText(line, 55, this.lineAt(i)));
    c.strokeStyle = c.fillStyle = PENCIL;
    c.lineCap = "round";
    for (const mark of this.marks) {
      if (!mark.done) continue;
      const [from, to] = this.span(mark.line);
      c.lineWidth = 5;
      c.beginPath();
      const end = from + (to - from) * mark.done;
      for (let x = from; x <= end; x += 4)
        c.lineTo(x, this.lineAt(mark.line) + step * 0.46 + Math.sin(x / 9) * 3.5);
      c.stroke();
      if (mark.done === 1) {
        mark.numbers.forEach((n, k) => {
          const x = Math.min(to + 42 + k * 54, WIDE - 30);
          c.beginPath();
          c.arc(x, this.lineAt(mark.line), 22, 0, 7);
          c.stroke();
          c.font = '700 28px "Schibsted Grotesk Variable", sans-serif';
          c.textAlign = "center";
          c.fillText(n, x, this.lineAt(mark.line) + 2);
          c.textAlign = "start";
        });
      }
    }
    if (this.inked) {
      const word = this.inked === "approved" ? "Approved" : "Rejected";
      c.save();
      c.translate(WIDE - 235, top + 150);
      c.rotate(-0.1);
      c.globalAlpha = 0.86;
      c.strokeStyle = c.fillStyle = this.inked === "approved" ? GREEN : PENCIL;
      c.lineWidth = 9;
      c.beginPath();
      c.roundRect(-190, -62, 380, 124, 14);
      c.stroke();
      c.font = '800 74px "Schibsted Grotesk Variable", sans-serif';
      c.textAlign = "center";
      c.fillText(word, 0, 6);
      c.restore();
    }
    texture.needsUpdate = true;
  }

  /** Left and right end of the text in a line. */
  span(line) {
    const text = this.paper.lines[line];
    const letter = this.paper.size * 0.6;
    const from = 55 + (text.length - text.trimStart().length) * letter;
    return [from, Math.min(55 + text.trimEnd().length * letter, WIDE - 115)];
  }

  makeOrder() {
    this.order = this.sheet(1.9, 1.5);
    this.drawOrder(null);
  }

  drawOrder(order) {
    const { canvas, texture } = this.order.userData;
    const c = canvas.getContext("2d");
    c.fillStyle = "#f3f8f2";
    c.fillRect(0, 0, canvas.width, canvas.height);
    c.fillStyle = INK;
    c.textBaseline = "middle";
    c.font = '800 66px "Schibsted Grotesk Variable", sans-serif';
    c.fillText(order?.po_number ?? "Purchase orders", 60, 95);
    c.font = '500 38px "Schibsted Grotesk Variable", sans-serif';
    c.fillText(order?.vendor ?? "", 60, 165, 900);
    c.strokeStyle = RULE;
    c.lineWidth = 3;
    for (let i = 0; i < 5; i++) {
      const y = 235 + i * 112;
      c.beginPath();
      c.moveTo(60, y);
      c.lineTo(WIDE - 60, y);
      c.stroke();
      const line = order?.lines[i];
      if (!line) continue;
      c.textAlign = "start";
      c.fillText(line.description, 60, y + 56, 660);
      c.textAlign = "end";
      c.fillText(line.price, WIDE - 60, y + 56, 220);
      c.textAlign = "start";
    }
    texture.needsUpdate = true;
  }

  makeFolder() {
    this.folder = new Group();
    const cover = this.solid(new BoxGeometry(1.5, 0.05, 1.95), "#2f6349");
    cover.position.y = 0.025;
    cover.receiveShadow = true;
    this.folder.add(cover);
    this.old = [0, 1, 2, 3].map((i) => {
      const page = this.solid(new BoxGeometry(1.32, 0.012, 1.76), i % 2 ? "#ffffff" : "#eef4ec", {
        roughness: 1,
      });
      page.receiveShadow = true;
      page.position.y = 0.065 + i * 0.016;
      // Ruled lines, not text: the agent reads these invoices, the visitor does not see them here.
      const rules = new Group();
      for (let k = 0; k < 6; k++) {
        const line = new Mesh(new PlaneGeometry(k ? 1 : 0.55, 0.03), new MeshBasicMaterial({ color: RULE }));
        line.quaternion.copy(FLAT);
        line.position.set(k ? 0 : -0.225, 0.0085, -0.65 + k * 0.24);
        rules.add(line);
      }
      page.add(rules);
      this.folder.add(page);
      return page;
    });
    this.scene.add(this.folder);
  }

  makeLens() {
    const lens = new Group();
    const ring = this.solid(new TorusGeometry(0.46, 0.045, 14, 56), GREEN, { metalness: 0.3, roughness: 0.35 });
    const grip = this.solid(new CylinderGeometry(0.055, 0.075, 0.95, 20), INK, { roughness: 0.4 });
    grip.position.set(0.7, -0.7, 0);
    grip.rotation.z = Math.PI / 4;
    // The glass shows the same sheet with a smaller piece of it, so it really magnifies.
    this.glassMap = this.invoice.userData.texture;
    this.glass = new Mesh(new CircleGeometry(0.45, 48), new MeshBasicMaterial({ map: this.glassMap }));
    const shine = new Mesh(new CircleGeometry(0.45, 48), new MeshBasicMaterial({
      color: "#d6ece0", transparent: true, opacity: 0.16, depthWrite: false }));
    shine.position.z = 0.01;
    lens.add(ring, grip, this.glass, shine);
    this.scene.add(lens);
    this.lens = lens;
  }

  makePencil() {
    const pencil = new Group(); // its tip is at the origin
    const lead = this.solid(new CylinderGeometry(0.022, 0.001, 0.07, 6), PENCIL);
    lead.position.y = 0.035;
    const wood = this.solid(new CylinderGeometry(0.06, 0.022, 0.13, 6), "#e8cf9f");
    wood.position.y = 0.135;
    const body = this.solid(new CylinderGeometry(0.06, 0.06, 1.5, 6), PENCIL, { roughness: 0.35 });
    body.position.y = 0.95;
    const end = this.solid(new CylinderGeometry(0.06, 0.06, 0.05, 6), INK);
    end.position.y = 1.725;
    pencil.add(lead, wood, body, end);
    this.scene.add(pencil);
    this.pencil = pencil;
  }

  makeStamp() {
    const stamp = new Group(); // its rubber is at the origin
    const rubber = this.solid(new BoxGeometry(0.98, 0.05, 0.36), INK);
    rubber.position.y = 0.025;
    const block = this.solid(new BoxGeometry(1.02, 0.16, 0.4), "#c99a5b");
    block.position.y = 0.13;
    const shape = [[0, 0.2], [0.13, 0.2], [0.07, 0.34], [0.07, 0.5], [0.16, 0.64], [0.17, 0.76], [0.1, 0.87], [0, 0.89]];
    const knob = this.solid(new LatheGeometry(shape.map(([x, y]) => new Vector2(x, y)), 28), GREEN, { roughness: 0.3 });
    stamp.add(rubber, block, knob);
    this.scene.add(stamp);
    this.stamp = stamp;
  }

  makeTray() {
    const tray = new Group();
    const depth = this.invoice.userData.height + 0.25;
    for (const [w, h, d, x, y, z] of [
      [SHEET + 0.25, 0.04, depth, 0, 0.02, 0],
      [0.05, 0.3, depth, -SHEET / 2 - 0.12, 0.15, 0],
      [0.05, 0.3, depth, SHEET / 2 + 0.12, 0.15, 0],
      [SHEET + 0.25, 0.3, 0.05, 0, 0.15, -depth / 2],
    ]) {
      const board = this.solid(new BoxGeometry(w, h, d), "#c99a5b");
      board.position.set(x, y, z);
      board.receiveShadow = true;
      tray.add(board);
    }
    this.scene.add(tray);
    this.tray = tray;
  }

  /** The writing mat under the invoice. */
  makeMat() {
    const w = SHEET + 0.9, h = this.invoice.userData.height + 0.62, round = 0.16;
    const shape = new Shape();
    shape.moveTo(-w / 2 + round, -h / 2);
    for (const [x, y, dx, dy] of [[1, -1, 0, 1], [1, 1, -1, 0], [-1, 1, 0, -1], [-1, -1, 1, 0]]) {
      const cx = (x * w) / 2, cy = (y * h) / 2;
      shape.lineTo(cx - (dy ? x * round : 0), cy - (dy ? 0 : y * round));
      shape.quadraticCurveTo(cx, cy, cx + dx * round, cy + dy * round);
    }
    const mat = this.solid(new ExtrudeGeometry(shape, { depth: 0.008, bevelEnabled: false }), "#9fc0a6", {
      roughness: 0.95 });
    mat.castShadow = false;
    mat.receiveShadow = true;
    mat.quaternion.copy(FLAT);
    this.scene.add(mat);
  }

  // ---- what happened

  /** `order` is the purchase order that the matcher chose, or null. */
  show(beats, { findings, matches, order }, skip) {
    const lines = this.paper.lines;
    const byLine = marksOf(lines, findings);
    const old = new Map(this.marks.map((m) => [m.line, m.done]));
    this.marks = Object.entries(byLine)
      .map(([line, numbers]) => ({ line: +line, numbers, done: old.get(+line) ?? 0 }))
      .filter((m) => m.line < this.paper.room);
    if (this.orderName !== order?.po_number) {
      this.orderName = order?.po_number;
      this.drawOrder(order);
    }
    this.links = matches
      .map(({ line, po_line }) => ({ row: lines.findIndex((l) => l.includes(line)), po_line }))
      .filter((m) => m.row >= 0 && m.row < this.paper.room && m.po_line > 0 && m.po_line < 6);
    if (beats.length > this.beats.length) this.hold = false; // something new happened
    this.beats = beats;
    this.tie();
    if (skip || this.still || this.at >= beats.length) this.finish();
    else if (this.at < 0) this.go(0);
    this.wake();
  }

  go(at) {
    this.at = at;
    this.t = 0;
    this.shaken = false;
    this.onBeat(this.beats[at], at);
  }

  finish() {
    this.at = this.beats.length - 1;
    this.t = 1e6;
    this.onBeat(this.beats[this.at], this.at);
    this.snap = true;
  }

  /** Show one step and stay there. */
  jump(at) {
    this.raise(false);
    this.go(at);
    this.hold = true;
    if (this.still) {
      this.t = 1e6;
      this.snap = true;
    }
    this.wake();
  }

  setView(name) {
    this.view = name;
    this.drag.set(0, 0);
    if (this.still) this.snap = true;
    this.wake();
  }

  turn(dx, dy) {
    if (this.lifted) return;
    this.drag.x = clamp(this.drag.x - dx * 0.006, -1.3, 1.3);
    this.drag.y = clamp(this.drag.y + dy * 0.005, -0.75, 0.4);
    this.wake();
  }

  /** Show what an object is, or nothing. */
  ask(name) {
    this.asked = this.asked === name ? null : name;
    this.wake();
  }

  replay() {
    this.hold = false;
    this.asked = null;
    this.marks.forEach((m) => (m.done = 0));
    this.raise(false);
    this.go(0);
    this.snap = true;
    this.wake();
  }

  raise(on) {
    this.raised = on;
    this.onRaise(on);
    if (this.still) this.snap = true;
    this.wake();
  }

  /** Name of the object at this place, both from -1 to 1. */
  hit(x, y) {
    const ray = new Raycaster();
    ray.setFromCamera(new Vector2(x, y), this.camera);
    const names = Object.keys(this.objects).filter((n) => this.objects[n].visible);
    const [first] = ray.intersectObjects(names.map((n) => this.objects[n]));
    if (!first) return null;
    return names.find((n) => {
      for (let o = first.object; o; o = o.parent) if (o === this.objects[n]) return true;
      return false;
    });
  }

  /** Last beat of this kind that has started, and whether it is running now. */
  part(kind) {
    const last = this.beats.findLastIndex((b, i) => i <= this.at && b.kind === kind);
    return { seen: last >= 0, now: last >= 0 && last === this.at, beat: this.beats[last] };
  }

  // ---- drawing

  resize(width, height) {
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 2));
    this.renderer.setSize(width, height, false);
    const aspect = width / height;
    this.narrow = aspect < 1.3;
    // Where things lie. On a narrow screen they lie behind the invoice instead of beside it.
    const deep = this.invoice.userData.height / 2;
    this.spots = this.narrow
      ? { order: [-1.12, -deep - 1.0, 0.05], folder: [1.12, -deep - 1.12, -0.09], tray: [0, -deep - 7],
          lens: [0.85, deep + 0.55], pencil: [-1.95, deep + 0.4], stamp: [-1.15, deep + 1.05],
          x: 2.15, back: -deep - 2.0, front: deep + 1.4 }
      : { order: [-2.33, -0.5, 0.07], folder: [2.2, -0.5, -0.08], tray: [-7.6, 0],
          lens: [1.95, 1.2], pencil: [-0.85, deep + 0.36], stamp: [-2.35, 1.0],
          x: 3.3, back: -1.6, front: deep + 0.75 };
    this.size = [width, height];
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();
    this.frame();
    this.tie();
    this.snap = true;
    this.wake();
  }

  /** For each view and each part of the desk, how far away the camera must be to see all of it. */
  frame() {
    const { x, back, front } = this.spots;
    const deep = this.invoice.userData.height / 2, half = SHEET / 2;
    const areas = {
      desk: [-x, x, back, front],
      paper: [-half - 0.55, half + 0.55, -deep - 0.3, deep + 0.4],
      check: this.narrow ? [-x, x, back, deep] : [-x, x, back, deep + 0.1],
    };
    this.poses = {};
    for (const view of Object.keys(ANGLES)) {
      for (const [area, [left, right, far, near]] of Object.entries(areas)) {
        const middle = new Vector3((left + right) / 2, 0, (far + near) / 2);
        const pose = { middle, high: ANGLES[view][0], side: ANGLES[view][1], away: 4 };
        for (; pose.away < 45; pose.away += 0.2) {
          this.place(pose);
          const fits = [[left, far], [right, far], [left, near], [right, near]].every(([px, pz]) => {
            const p = new Vector3(px, 0, pz).project(this.camera);
            return Math.abs(p.x) < 0.98 && Math.abs(p.y) < 0.95;
          });
          if (fits) break;
        }
        if (view === "side") pose.away *= 0.86; // the corners of the desk are empty
        this.poses[`${view} ${area}`] = pose;
      }
    }
  }

  place({ middle, high, side, away }) {
    this.camera.position.set(
      middle.x + Math.sin(side) * Math.cos(high) * away,
      Math.sin(high) * away,
      middle.z + Math.cos(side) * Math.cos(high) * away,
    );
    this.camera.lookAt(middle);
    this.camera.updateMatrixWorld();
  }

  /** Threads between the lines of the order and the lines of the invoice. */
  tie() {
    if (!this.spots) return;
    this.threads.children.forEach((t) => (t.geometry.dispose(), t.material.dispose()));
    this.threads.clear();
    const [x, z, turn] = this.spots.order;
    const { width, height } = this.order.userData;
    const tall = this.invoice.userData.height;
    for (const { row, po_line } of this.links ?? []) {
      const y = (235 + (po_line - 1) * 112 + 56) / this.order.userData.canvas.height - 0.5;
      // Beside the invoice the thread goes straight across, behind it around the left side.
      const from = new Vector3((width / 2 - 0.06) * (this.narrow ? -1 : 1), 0, y * height).applyAxisAngle(UP, turn).add(new Vector3(x, 0.03, z));
      const to = new Vector3(-SHEET / 2 + 0.09, 0.03,
        (this.lineAt(row) / this.invoice.userData.canvas.height - 0.5) * tall);
      const top = from.clone().lerp(to, 0.5).setY(0.4);
      if (this.narrow) top.x -= 0.45;
      const bad = this.marks.some((m) => m.line === row);
      const tube = new TubeGeometry(new CatmullRomCurve3([from, top, to]), 48, 0.014, 6);
      const thread = this.solid(tube, bad ? PENCIL : GREEN);
      thread.userData.all = tube.index.count;
      this.threads.add(thread);
    }
  }

  wake() {
    this.idle = 0;
    if (!this.frameId && this.visible && !this.gone) {
      this.last = performance.now();
      this.frameId = requestAnimationFrame(this.tick);
    }
  }

  tick = (now) => {
    this.frameId = 0;
    const dt = Math.min((now - this.last) / 1000, 0.05);
    this.last = now;
    this.step(dt);
    this.renderer.render(this.scene, this.camera);
    // Stop drawing when nothing moves any more.
    this.idle = this.moved > 0.0004 || this.busy ? 0 : this.idle + 1;
    if (this.idle < 6 && this.visible && !this.gone) this.frameId = requestAnimationFrame(this.tick);
  };

  setVisible(on) {
    this.visible = on;
    if (on) this.wake();
  }

  /** Move an object part of the way to where it should be. */
  toward(object, position, turn, dt, speed = 7) {
    const part = this.snap ? 1 : 1 - Math.exp(-speed * dt);
    this.moved = Math.max(this.moved, object.position.distanceTo(position) * (this.snap ? 0 : 1));
    object.position.lerp(position, part);
    if (turn) {
      this.moved = Math.max(this.moved, object.quaternion.angleTo(turn) * (this.snap ? 0 : 1));
      object.quaternion.slerp(turn, part);
    }
  }

  step(dt) {
    if (!this.spots || !this.beats.length) return;
    this.moved = 0;
    this.t += dt;
    const beat = this.beats[this.at];
    const long = lengthOf(beat, this.marks.length);
    if (!this.hold && this.t >= long && beat.done && this.beats[this.at + 1]) this.go(this.at + 1);
    this.busy = this.t < long + 1 || !this.beats[this.at].done;
    const { t } = this;
    const read = this.part("read"), check = this.part("check"), rules = this.part("rules");
    const lifted = this.raised || (this.part("ask").now && t > 0.35);
    this.lifted = lifted;
    this.moveCamera(dt, long);
    this.moveInvoice(dt, lifted);
    this.moveLens(dt, read.now, t, lifted);
    this.moveOrder(dt, check, t);
    this.moveThreads(check, t, lifted);
    this.moveFolder(dt, check, t);
    this.movePencil(dt, rules, t);
    this.moveStamp(dt, t);
    this.moveLabels();
    this.snap = false;
  }

  /** The camera goes closer to the part of the desk where the work is. */
  moveCamera(dt, long) {
    const { kind } = this.beats[this.at];
    const over = !this.hold && this.at === this.beats.length - 1 && this.t > long + 0.6;
    const area = this.view !== "follow" || over || this.lifted ? "desk"
      : { read: "paper", check: "check", rules: "paper", stamp: "paper" }[kind] ?? "desk";
    const goal = this.poses[`${this.view} ${area}`];
    const high = clamp(goal.high + this.drag.y, 0.35, 1.54), side = goal.side + this.drag.x;
    const away = goal.away * (1 + Math.abs(this.drag.x) * 0.12 + Math.abs(high - goal.high) * 0.1);
    this.now ??= { ...goal, middle: goal.middle.clone() };
    const part = this.snap ? 1 : 1 - Math.exp(-3.6 * dt);
    const { now } = this;
    this.moved = Math.max(this.moved, now.middle.distanceTo(goal.middle), Math.abs(now.away - away),
      Math.abs(now.high - high), Math.abs(now.side - side));
    now.middle.lerp(goal.middle, part);
    now.away += (away - now.away) * part;
    now.high += (high - now.high) * part;
    now.side += (side - now.side) * part;
    this.shake *= Math.exp(-9 * dt);
    this.place({ ...now, away: now.away + Math.sin(this.t * 70) * this.shake });
  }

  /** Paper bends while it is lifted or put down. */
  bendInvoice(dt, goal) {
    const place = this.invoice.geometry.attributes.position;
    this.flat ??= Float32Array.from({ length: place.count }, (_, i) => place.getZ(i));
    const want = this.still ? 0 : clamp(goal, -0.42, 0.42);
    this.bend += (want - this.bend) * (1 - Math.exp(-9 * dt));
    if (Math.abs(this.bend - (this.bent ?? 0)) < 0.002) return;
    this.bent = this.bend;
    const { height } = this.invoice.userData;
    for (let i = 0; i < place.count; i++) {
      const end = (2 * place.getY(i)) / height;
      place.setZ(i, this.flat[i] + this.bend * end * end);
    }
    place.needsUpdate = true;
    this.invoice.geometry.computeVertexNormals();
  }

  moveLabels() {
    if (!this.labels || !this.size) return;
    const beat = this.beats[this.at];
    const busy = this.hold || this.busy;
    const active = !busy || this.lifted ? []
      : { read: ["reader"], check: beat.who, rules: ["rules"], stamp: ["stamp"] }[beat.kind] ?? [];
    const [width, height] = this.size;
    for (const [name, element] of Object.entries(this.labels)) {
      const show = !this.lifted && (active.includes(name) || this.asked === name);
      element.classList.toggle("shown", show);
      element.classList.toggle("asked", this.asked === name);
      element.classList.toggle("ready", !!beat.finished?.includes(name) || this.hold);
      if (!show) continue;
      const point = this.objects[name].position.clone();
      point.y += name === "stamp" ? 1 : 0.15;
      if (name === "matcher") point.z -= 0.8;
      if (name === "risk") point.z -= 1.05;
      if (name === "reader") point.z -= 0.5;
      if (name === "rules") point.x += 0.8;
      point.project(this.camera);
      const w = element.offsetWidth / 2 + 6, h = element.offsetHeight + 50; // below the view buttons
      const left = clamp(((point.x + 1) / 2) * width, w, width - w);
      const top = clamp(((1 - point.y) / 2) * height, h, height - 4);
      element.style.transform = `translate(${left}px, ${top}px) translate(-50%, -100%)`;
    }
  }

  moveInvoice(dt, lifted) {
    // High above the desk its shadow would fall far away from it.
    this.invoice.castShadow = this.invoice.position.y < 1.5;
    const tray = this.beats[this.at].kind === "tray";
    const [x, z] = this.spots.tray;
    this.tray.position.set(x, 0, z);
    this.tray.visible = tray || this.invoice.position.distanceTo(this.tray.position) < 2;
    if (lifted) {
      // In front of the camera and square to it, so the text can be read.
      const { width, height } = this.invoice.userData;
      const half = Math.tan((this.camera.fov * Math.PI) / 360);
      const far = Math.max(height / (2 * half), width / (2 * half * this.camera.aspect)) * 1.04;
      const spot = new Vector3(0, 0, -far).applyMatrix4(this.camera.matrixWorld);
      this.bendInvoice(dt, this.invoice.position.distanceTo(spot) * 0.09);
      this.toward(this.invoice, spot, this.camera.quaternion, dt, 5);
    } else {
      const press = this.beats[this.at].kind === "stamp" && Math.abs(this.t - 0.62) < 0.05 ? 0.004 : 0.02;
      this.bendInvoice(dt, (this.invoice.position.y - 0.02) * 0.07);
      this.toward(this.invoice, tray ? new Vector3(x, 0.08, z) : new Vector3(0, press, 0), FLAT, dt, 6);
    }
  }

  moveLens(dt, now, t, lifted) {
    const tilt = new Quaternion().setFromAxisAngle(UP, 0.5).multiply(FLAT);
    const { height, canvas } = this.invoice.userData;
    const reading = now && t > 0.45;
    if (reading) {
      // Line by line over the text that is really there.
      const rows = Math.min(this.paper.lines.length, this.paper.room);
      const place = ((t - 0.45) * 0.62) % 1;
      const row = place * (rows - 1);
      const [from, to] = this.span(Math.floor(row));
      const side = 0.5 - 0.5 * Math.cos((t - 0.45) * 7);
      const x = ((from + Math.max(to - from, 200) * side) / WIDE - 0.5) * SHEET;
      const z = (this.lineAt(row) / canvas.height - 0.5) * height;
      this.toward(this.lens, new Vector3(x, 0.4, z), tilt, dt, 9);
    } else {
      this.toward(this.lens, new Vector3(this.spots.lens[0], 0.05, this.spots.lens[1]), tilt, dt);
    }
    this.lens.visible = !lifted;
    // The point of the sheet that the camera sees through the middle of the glass.
    const eye = this.camera.position;
    const ray = this.lens.position.clone().sub(eye);
    const spot = eye.clone().addScaledVector(ray, (this.invoice.position.y - eye.y) / ray.y);
    const over = Math.abs(spot.x) < SHEET / 2 && Math.abs(spot.z) < height / 2 && !lifted
      && Math.abs(this.invoice.position.x) < 0.3;
    this.glass.visible = over;
    if (!over) return;
    const uv = this.glass.geometry.attributes.uv, p = this.glass.geometry.attributes.position;
    const zoom = 1.7, turn = 0.5;
    for (let i = 0; i < uv.count; i++) {
      const a = p.getX(i) / zoom, b = p.getY(i) / zoom;
      const dx = a * Math.cos(turn) - b * Math.sin(turn), dy = a * Math.sin(turn) + b * Math.cos(turn);
      uv.setXY(i, clamp((spot.x + dx) / SHEET + 0.5), clamp(0.5 - (spot.z - dy) / height));
    }
    uv.needsUpdate = true;
  }

  moveOrder(dt, check, t) {
    const [x, z, turn] = this.spots.order;
    const matching = check.now && check.beat.who.includes("matcher") && !check.beat.finished.includes("matcher");
    const here = check.seen && (matching || this.orderName);
    const away = this.narrow ? new Vector3(x - 3.4, 0.02, z) : new Vector3(x - 3.6, 0.02, z - 0.6);
    const shake = matching ? Math.sin(t * 3) * 0.05 : 0;
    this.toward(this.order, here ? new Vector3(x, 0.02 + Math.abs(shake), z) : away, turned(turn + shake), dt, 5);
  }

  moveThreads(check, t, lifted) {
    const drawn = !check.seen ? 0 : check.now ? smooth((t - 1.1) / 1.1) : 1;
    const ready = this.order.position.distanceTo(new Vector3(this.spots.order[0], 0.02, this.spots.order[1])) < 0.15;
    this.threads.visible = !lifted && ready && drawn > 0;
    for (const thread of this.threads.children)
      thread.geometry.setDrawRange(0, Math.floor((thread.userData.all / 3) * drawn) * 3);
  }

  moveFolder(dt, check, t) {
    const [x, z, turn] = this.spots.folder;
    this.folder.position.set(x, 0, z);
    this.folder.rotation.y = turn;
    const open = check.now && check.beat.who.includes("risk")
      && (t < 2.1 || !check.beat.finished.includes("risk"));
    this.old.forEach((page, i) => {
      const wave = open ? 0.5 + 0.5 * Math.sin(t * 3.2 - i * 0.9) : 0;
      const side = i - 1.5;
      const spot = new Vector3(open ? side * 0.16 : 0, 0.065 + i * 0.016 + wave * 0.22 * (i > 1), open ? -Math.abs(side) * 0.05 : 0);
      this.toward(page, spot, new Quaternion().setFromAxisAngle(UP, open ? -side * 0.13 : side * 0.012), dt, 8);
    });
  }

  movePencil(dt, rules, t) {
    const rest = new Quaternion().setFromAxisAngle(new Vector3(0, 0, 1), -Math.PI / 2 + 0.04)
      .premultiply(new Quaternion().setFromAxisAngle(UP, 0.14));
    const hold = new Quaternion().setFromAxisAngle(new Vector3(0.55, 0, -0.83).normalize(), 0.62);
    let changed = false, writing = null;
    this.marks.forEach((mark, i) => {
      const done = !rules.seen ? 0 : rules.now ? smooth((t - 0.45 - i * 0.8) / 0.6) : 1;
      if (rules.now && t > 0.1 + i * 0.8 && t < 1.15 + i * 0.8) writing = { mark, done };
      if (done !== mark.done) {
        mark.done = done;
        changed = true;
      }
    });
    if (changed) this.drawInvoice();
    if (writing) {
      const [from, to] = this.span(writing.mark.line);
      const px = from + (to - from) * writing.done;
      const { canvas, height } = this.invoice.userData;
      const spot = new Vector3((px / WIDE - 0.5) * SHEET, 0.03,
        ((this.lineAt(writing.mark.line) + this.paper.step * 0.46) / canvas.height - 0.5) * height);
      this.toward(this.pencil, spot, hold, dt, writing.done > 0 ? 30 : 11);
    } else {
      this.toward(this.pencil, new Vector3(this.spots.pencil[0], 0.07, this.spots.pencil[1]), rest, dt);
    }
  }

  moveStamp(dt, t) {
    const { now, beat } = this.part("stamp");
    const home = new Vector3(this.spots.stamp[0], 0, this.spots.stamp[1]);
    const { height, canvas } = this.invoice.userData;
    const spot = new Vector3(((WIDE - 235) / WIDE - 0.5) * SHEET, 0, ((this.paper.top + 150) / canvas.height - 0.5) * height);
    const straight = new Quaternion(), aim = new Quaternion().setFromAxisAngle(UP, 0.1);
    if (now && t < 0.45) this.toward(this.stamp, spot.setY(1.1), aim, dt, 10);
    else if (now && t < 0.78) this.toward(this.stamp, spot.setY(0.03), aim, dt, 32);
    else this.toward(this.stamp, home, straight, dt, 6);
    const ink = now && t > 0.6 ? beat.result : null;
    if (ink && t < 0.8 && !this.shaken) {
      this.shaken = true;
      if (!this.still) this.shake = 0.09;
    }
    if (ink !== (this.inked ?? null)) {
      this.inked = ink;
      this.drawInvoice();
    }
  }

  dispose() {
    this.gone = true;
    cancelAnimationFrame(this.frameId);
    this.scene.traverse((o) => {
      o.geometry?.dispose();
      o.material?.map?.dispose();
      o.material?.dispose();
    });
    this.renderer.dispose();
    this.renderer.forceContextLoss();
  }
}
