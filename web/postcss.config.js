// The project uses plain CSS and needs no PostCSS plugins. This file exists so that Vite
// stops its upward search here: without it, Vite walks past the repo and picks up whatever
// postcss.config.js happens to sit in the user's home directory, which on at least one
// machine requires a Tailwind plugin this project does not install.
export default { plugins: {} };
