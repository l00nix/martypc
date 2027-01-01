//! Browser NE2000 callbacks for the 8-bit XT bus.
use wasm_bindgen::prelude::*;

#[wasm_bindgen]
extern "C" {
    #[wasm_bindgen(js_namespace = window, js_name = martyNicEnabled)]
    pub fn enabled() -> bool;
    #[wasm_bindgen(js_namespace = window, js_name = martyNicRead)]
    pub fn read(reg: u8) -> u8;
    #[wasm_bindgen(js_namespace = window, js_name = martyNicWrite)]
    pub fn write(reg: u8, value: u8);
    #[wasm_bindgen(js_namespace = window, js_name = martyNicIrq)]
    pub fn interrupt() -> bool;
}
