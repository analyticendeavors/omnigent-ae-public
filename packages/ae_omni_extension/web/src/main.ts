// The bundle's entry: the shared first styles, then the areas that register themselves, then the page (start.ts).
// The order of these imports is the order of the built stylesheet.

import "./baseStyles";
import { startApp } from "./start";

startApp();
