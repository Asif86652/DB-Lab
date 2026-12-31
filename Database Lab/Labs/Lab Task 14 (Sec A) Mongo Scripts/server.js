/*
 * Run:  npm install && cp .env.example .env && npm start
 */
require("dotenv").config();
const express = require("express");
const cors = require("cors");
const mongoose = require("mongoose");

const app = express();

// ---------- Middleware ----------
// CORS_ORIGIN="*" allows any frontend. In production, set a comma-separated
// list of allowed origins, e.g. "https://myapp.com,http://localhost:3000"
const origins = (process.env.CORS_ORIGIN || "*").split(",").map((s) => s.trim());
app.use(cors({ origin: origins.includes("*") ? "*" : origins }));
app.use(express.json());

// ---------- Model (rename/extend as needed) ----------
const itemSchema = new mongoose.Schema(
  {
    name: { type: String, required: true, trim: true },
    description: { type: String, default: "" },
    // add your own fields here
  },
  { timestamps: true }
);
const Item = mongoose.model("Item", itemSchema);

// ---------- Routes ----------
app.get("/api/health", (_req, res) =>
  res.json({ status: "ok", db: mongoose.connection.readyState === 1 })
);

// Create
app.post("/api/items", async (req, res, next) => {
  try {
    res.status(201).json(await Item.create(req.body));
  } catch (err) {
    next(err);
  }
});

// Read all
app.get("/api/items", async (_req, res, next) => {
  try {
    res.json(await Item.find().sort({ createdAt: -1 }));
  } catch (err) {
    next(err);
  }
});

// Read one
app.get("/api/items/:id", async (req, res, next) => {
  try {
    const item = await Item.findById(req.params.id);
    if (!item) return res.status(404).json({ error: "Not found" });
    res.json(item);
  } catch (err) {
    next(err);
  }
});

// Update
app.put("/api/items/:id", async (req, res, next) => {
  try {
    const item = await Item.findByIdAndUpdate(req.params.id, req.body, {
      new: true,
      runValidators: true,
    });
    if (!item) return res.status(404).json({ error: "Not found" });
    res.json(item);
  } catch (err) {
    next(err);
  }
});

// Delete
app.delete("/api/items/:id", async (req, res, next) => {
  try {
    const item = await Item.findByIdAndDelete(req.params.id);
    if (!item) return res.status(404).json({ error: "Not found" });
    res.status(204).end();
  } catch (err) {
    next(err);
  }
});

// ---------- Error handling ----------
app.use((req, res) => res.status(404).json({ error: "Route not found" }));
app.use((err, _req, res, _next) => {
  console.error(err);
  const status = err.name === "ValidationError" || err.name === "CastError" ? 400 : 500;
  res.status(status).json({ error: err.message });
});

// ---------- Start ----------
const PORT = process.env.PORT || 5000;
const MONGO_URI = process.env.MONGO_URI || "mongodb://127.0.0.1:27017/myapp";

mongoose
  .connect(MONGO_URI)
  .then(() => {
    console.log("MongoDB connected");
    app.listen(PORT, () => console.log(`API running on http://localhost:${PORT}`));
  })
  .catch((err) => {
    console.error("MongoDB connection failed:", err.message);
    process.exit(1);
  });
