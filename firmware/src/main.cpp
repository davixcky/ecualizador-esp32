// Ecualizador de audio de tres bandas con visualizador — firmware del ESP32 principal.
//
// Núcleo 0, tarea `adquisicion`: toma 1024 muestras de la salida ecualizada a 20 kS/s,
// lee los tres detectores de pico y VREF, calcula la FFT y deja el resultado en `ultima`.
// Núcleo 1, `loop()`: atiende la página web del punto de acceso Wi-Fi y presenta los datos:
//   - esp32dev/e2/e3/e4: dibuja la vista activa en la TFT por franjas y atiende el pulsador.
//   - e5cyd (E.5, DevKit V1 de 30 pines): no hay TFT directa; transmite niveles y espectro
//     a la pantalla de la tapa por ESP-NOW en difusión (decisión del usuario, 2026-11-24)
//     y, como respaldo cableado, por Serial2 (GPIO17/16). Ver enlace_cyd.h. PROPUESTA:
//     ningún enlace con la pantalla está todavía en el esquemático.
#ifndef PLACA_E5CYD
#include <Adafruit_GFX.h>
#include <Adafruit_ST7789.h>
#include <SPI.h>
#endif
#include <Adafruit_NeoPixel.h>
#include <Arduino.h>
#include <WebServer.h>
#include <WiFi.h>
#ifdef PLACA_E5CYD
#include <esp_now.h>
#endif
#include <driver/adc.h>
#include <esp_adc_cal.h>
#include <esp_timer.h>

#include "config.h"
#include "dsp.h"
#ifdef PLACA_E5CYD
#include "enlace_cyd.h"
#else
#include "interfaz.h"
#endif
#include "web.h"

#ifdef PLACA_E5CYD
// Largo de la forma de onda capturada (igual a interfaz::ANCHO de las variantes con TFT).
// Hoy ninguna vista del e5cyd la usa, pero mantenerla deja `Medida` idéntica entre variantes.
constexpr int ANCHO = 320;
#else
using interfaz::ALTO;
using interfaz::ANCHO;

static Adafruit_ST7789 tft(TFT_CS, TFT_DC, TFT_RST);
#endif
static Adafruit_NeoPixel leds(NEOPIXEL_CANTIDAD, PIN_NEOPIXEL, NEO_GRB + NEO_KHZ800);
static WebServer servidor(80);
static esp_adc_cal_characteristics_t cal;

// ---------------------------------------------------------------- resultado compartido
struct Medida {
  dsp::Espectro esp;
  float banda_mv[3];
  float onda_v[ANCHO];
  uint32_t n;            // número de bloque, para saber si hay datos nuevos
};
static Medida ultima;
static portMUX_TYPE candado = portMUX_INITIALIZER_UNLOCKED;

#if defined(PLACA_E3) || defined(PLACA_E4) || defined(PLACA_E5CYD)
static constexpr adc1_channel_t CH_VREF = ADC1_CHANNEL_7;    // GPIO35
static constexpr adc1_channel_t CH_FFT = ADC1_CHANNEL_6;     // GPIO34
static constexpr adc1_channel_t CH_BANDA[3] = {ADC1_CHANNEL_3,   // GPIO39 graves
                                               ADC1_CHANNEL_0,   // GPIO36 medios
                                               ADC1_CHANNEL_4};  // GPIO32 agudos
#elif defined(PLACA_E2)
static constexpr adc1_channel_t CH_VREF = ADC1_CHANNEL_4;    // GPIO32
static constexpr adc1_channel_t CH_FFT = ADC1_CHANNEL_5;     // GPIO33
static constexpr adc1_channel_t CH_BANDA[3] = {ADC1_CHANNEL_6,   // GPIO34 graves
                                               ADC1_CHANNEL_0,   // GPIO36 medios
                                               ADC1_CHANNEL_3};  // GPIO39 agudos
#else
static constexpr adc1_channel_t CH_VREF = ADC1_CHANNEL_0;    // GPIO36
static constexpr adc1_channel_t CH_FFT = ADC1_CHANNEL_5;     // GPIO33
static constexpr adc1_channel_t CH_BANDA[3] = {ADC1_CHANNEL_6,   // GPIO34 graves
                                               ADC1_CHANNEL_7,   // GPIO35 medios
                                               ADC1_CHANNEL_4};  // GPIO32 agudos
#endif

static float leer_v(adc1_channel_t ch, int n) {
  uint32_t suma = 0;
  for (int i = 0; i < n; ++i) suma += adc1_get_raw(ch);
  return esp_adc_cal_raw_to_voltage(suma / n, &cal) / 1000.0f;
}

// R33–R40 atenúan cada señal analógica 2:1 alrededor de VREF para proteger el
// ESP32 de las salidas de los LM324 alimentados a 5 V. Reconstruye la tensión RAW.
static float desatenuar_adc(float vadc, float vref) {
#ifdef PLACA_E2
  // La propuesta E.2 archivada conserva las entradas directas del diseño MCP6004.
  return vadc;
#else
  return vref + 2.0f * (vadc - vref);
#endif
}

static void adquisicion(void*) {
  static uint16_t crudo[dsp::N];
  static float v[dsp::N];
  static float trabajo[2 * dsp::N];
  Medida m{};
  const int64_t periodo_us = 1000000 / MUESTREO_HZ;
  for (;;) {
    // 1) bloque de N muestras a ritmo fijo (51,2 ms)
    int64_t t = esp_timer_get_time();
    for (int i = 0; i < dsp::N; ++i) {
      while (esp_timer_get_time() < t) {
      }
      crudo[i] = adc1_get_raw(CH_FFT);
      t += periodo_us;
    }
    // 2) detectores de pico (tensiones casi continuas) y VREF
    const float vref = leer_v(CH_VREF, PROMEDIO_DET);
    for (int b = 0; b < 3; ++b)
      m.banda_mv[b] = dsp::nivel_mv(desatenuar_adc(leer_v(CH_BANDA[b], PROMEDIO_DET), vref), vref);
    // 3) espectro
    for (int i = 0; i < dsp::N; ++i) {
      const float vadc = esp_adc_cal_raw_to_voltage(crudo[i], &cal) / 1000.0f;
      v[i] = desatenuar_adc(vadc, vref);
    }
    dsp::analizar(v, m.esp, trabajo);
    // 4) forma de onda disparada en el primer cruce ascendente por VREF
    int k0 = 0;
    for (int i = 1; i < dsp::N - ANCHO; ++i)
      if (v[i - 1] < vref && v[i] >= vref) {
        k0 = i;
        break;
      }
    for (int i = 0; i < ANCHO; ++i) m.onda_v[i] = v[k0 + i] - vref;
    m.n++;
    portENTER_CRITICAL(&candado);
    ultima = m;
    portEXIT_CRITICAL(&candado);
    vTaskDelay(1);
  }
}

// ---------------------------------------------------------------- página web
static Medida web_m;

static void responder_datos() {
  portENTER_CRITICAL(&candado);
  web_m = ultima;
  portEXIT_CRITICAL(&candado);
  String j;
  j.reserve(600);
  j += "{\"b\":[";
  for (int i = 0; i < 3; ++i) {
    j += String(dsp::nivel_db(web_m.banda_mv[i]), 1);
    j += i < 2 ? "," : "],\"mv\":[";
  }
  for (int i = 0; i < 3; ++i) {
    j += String(web_m.banda_mv[i], 0);
    j += i < 2 ? "," : "],\"s\":[";
  }
  for (int i = 0; i < dsp::BARRAS; ++i) {
    j += String(web_m.esp.barras_db[i], 1);
    j += i < dsp::BARRAS - 1 ? "," : "],";
  }
  j += "\"rms\":" + String(web_m.esp.rms_dbfs, 1) + ",\"pico\":" + String(web_m.esp.pico_hz, 0) +
       ",\"clip\":" + (web_m.esp.recorte ? "true" : "false") + "}";
  servidor.send(200, "application/json", j);
}

#ifdef PLACA_E5CYD
// ------------------------------------------------- enlace con la pantalla CYD (PROPUESTA)
// Una trama por bloque de FFT hacia la pantalla de la tapa, por DOS transportes a la vez:
// ESP-NOW en difusión (decisión del usuario, 2026-11-24) y UART2 como respaldo cableado.
// El protocolo vive en enlace_cyd.h (copia idéntica en firmware-cyd/include/). El pulsador
// SW1 queda sin efecto en esta variante: la pantalla dibuja una única vista.
//
// Convivencia Wi-Fi: esta variante conserva el punto de acceso y la página web. ESP-NOW
// comparte la radio emitiendo por la interfaz del AP (WIFI_IF_AP), y el AP se fija en el
// canal 1, que es donde escucha la pantalla; si algún día se cambia el canal del AP hay
// que cambiarlo también en el receptor.
static_assert(enlace_cyd::BARRAS == dsp::BARRAS, "el protocolo y el DSP deben acordar las barras");

#define CANAL_WIFI 1  // canal del AP y de la difusión ESP-NOW (el receptor escucha aquí)
static const uint8_t DIFUSION[6] = {0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF};
static bool espnow_listo = false;

// ---- mando de luces $EQ5L (pantalla -> este ESP32), volátil: se pierde al reiniciar.
// La retrollamada de ESP-NOW corre en la tarea Wi-Fi: solo copia la trama cruda; loop()
// la interpreta y aplica. El respaldo UART2 llega por el mismo loop().
static enlace_cyd::Luces luces;  // estado vigente de la tira (arranca como el original)

// Pico vigente de cada banda en mV, con caída suave, para el modo NIVELES de la tira.
// Lo alimenta loop() con cada bloque nuevo; lo consume aplicar_luces().
static float nivel_mv[enlace_cyd::BANDAS] = {0.0f, 0.0f, 0.0f};

// Pico lento de cada banda, para el punto de retención que marca el máximo reciente.
static float pico_mv[enlace_cyd::BANDAS] = {0.0f, 0.0f, 0.0f};
static bool recorte_tira = false;
static float destello[enlace_cyd::BANDAS] = {0.0f, 0.0f, 0.0f};  // golpe reciente, 0..1
static float previo[enlace_cyd::BANDAS] = {0.0f, 0.0f, 0.0f};
static float barras_tira[enlace_cyd::BARRAS];                    // espectro para el modo ESPECTRO

// Nivel normalizado 0..1 de una banda. La escala es en dB respecto a la plena escala de
// 0,8 V de pico (la misma del protocolo): -30 dB deja la barra vacía y 0 dB la llena. Con
// escala lineal la música se quedaría casi siempre en el primer píxel.
// Devuelve un valor CONTINUO, no un número de píxeles: así la barra puede moverse con
// resolución de subpíxel y no salta en cuatro escalones.
static constexpr int POR_BANDA = NEOPIXEL_CANTIDAD / enlace_cyd::BANDAS;
static float nivel_norm(float mv) {
  if (mv <= 1.0f) return 0.0f;
  const float x = (20.0f * log10f(mv / 800.0f) + 30.0f) / 30.0f;
  return x < 0.0f ? 0.0f : (x > 1.0f ? 1.0f : x);
}
static portMUX_TYPE candado_luces = portMUX_INITIALIZER_UNLOCKED;
static char espnow_linea[ESP_NOW_MAX_DATA_LEN + 1];
static volatile bool espnow_pendiente = false;

static void al_recibir_espnow(const uint8_t*, const uint8_t* datos, int n) {
  if (n <= 0 || n > ESP_NOW_MAX_DATA_LEN) return;
  portENTER_CRITICAL(&candado_luces);
  memcpy(espnow_linea, datos, n);
  espnow_linea[n] = '\0';
  espnow_pendiente = true;
  portEXIT_CRITICAL(&candado_luces);
}

// Llamar después de WiFi.softAP (la interfaz del AP ya existe y está en CANAL_WIFI).
static void iniciar_espnow() {
  if (esp_now_init() != ESP_OK) {
    Serial.println("ESP-NOW no inició: queda solo el respaldo UART");
    return;
  }
  esp_now_register_recv_cb(al_recibir_espnow);
  esp_now_peer_info_t par{};
  memcpy(par.peer_addr, DIFUSION, sizeof DIFUSION);
  par.channel = CANAL_WIFI;
  par.ifidx = WIFI_IF_AP;  // emite por la interfaz del punto de acceso
  par.encrypt = false;     // la difusión ESP-NOW no admite cifrado
  espnow_listo = esp_now_add_peer(&par) == ESP_OK;
  if (!espnow_listo) Serial.println("ESP-NOW sin par de difusión: queda solo el respaldo UART");
}

// Devuelve true si llegó una orden de luces válida por ESP-NOW o por el respaldo UART2.
static bool recibir_luces() {
  bool nuevas = false;
  if (espnow_pendiente) {
    char linea[ESP_NOW_MAX_DATA_LEN + 1];
    portENTER_CRITICAL(&candado_luces);
    memcpy(linea, espnow_linea, sizeof linea);
    espnow_pendiente = false;
    portEXIT_CRITICAL(&candado_luces);
    if (enlace_cyd::parsear_luces(linea, luces)) nuevas = true;
  }
  static char linea2[enlace_cyd::LINEA_MAX];
  static int n = 0;
  while (Serial2.available() > 0) {
    const char c = (char)Serial2.read();
    if (c == '\n' || c == '\r') {
      linea2[n] = '\0';
      if (n > 0 && enlace_cyd::parsear_luces(linea2, luces)) nuevas = true;
      n = 0;
    } else if (n < (int)sizeof linea2 - 1) {
      linea2[n++] = c;
    } else {
      n = 0;  // línea demasiado larga (ruido): descartar y resincronizar
    }
  }
  return nuevas;
}

// Vuelca el estado `luces` en la tira. Solo lo llama loop(): la tarea de adquisición no
// toca la tira, igual que en el diseño original.
// Patron de prueba: un color distinto en cada uno de los 12 segmentos (3 bandas x 4), para
// comprobarlos uno a uno. Se enciende desde la web con /luces?test=1 y lo cancela cualquier
// otro mando salvo el brillo, que sigue siendo util mientras se mira la tira.
static bool prueba_tira = false;

static void aplicar_luces() {
  if (prueba_tira) {
    leds.setBrightness(luces.brillo < 64 ? 64 : luces.brillo);  // que se distinga el tono
    for (int i = 0; i < NEOPIXEL_CANTIDAD; ++i)
      leds.setPixelColor(i, leds.gamma32(leds.ColorHSV(
          (uint16_t)((uint32_t)i * 65536UL / NEOPIXEL_CANTIDAD), 255, 255)));
    leds.show();
    return;
  }
  if (!luces.encendido) {
    leds.clear();
    leds.show();
    return;
  }
  leds.setBrightness(luces.brillo);
  switch (luces.modo) {
    case enlace_cyd::LUCES_FIJO:
      for (int i = 0; i < NEOPIXEL_CANTIDAD; ++i)
        leds.setPixelColor(i, leds.Color(luces.r, luces.g, luces.b));
      break;
    case enlace_cyd::LUCES_ARCOIRIS: {
      // rueda de tonos repartida en los 12 píxeles lógicos; una vuelta cada ~8 s
      const uint16_t base = (uint16_t)(millis() * 8);
      for (int i = 0; i < NEOPIXEL_CANTIDAD; ++i)
        leds.setPixelColor(i, leds.gamma32(leds.ColorHSV(base + (uint16_t)(i * 65536L / NEOPIXEL_CANTIDAD))));
      break;
    }
    case enlace_cyd::LUCES_ESPECTRO: {
      // La tira entera como un espectro (2026-11-30): los BARRAS valores de la FFT se
      // reparten entre los píxeles, el COLOR lo pone la frecuencia (el mismo degradado
      // naranja -> verde -> azul de la gráfica web) y el BRILLO la magnitud en dB.
      const int por_pixel = enlace_cyd::BARRAS / NEOPIXEL_CANTIDAD;
      for (int i = 0; i < NEOPIXEL_CANTIDAD; ++i) {
        float db = -99.0f;                       // el máximo del tramo: responde mejor
        for (int k = 0; k < por_pixel; ++k) {
          const int j = i * por_pixel + k;
          if (j < enlace_cyd::BARRAS && barras_tira[j] > db) db = barras_tira[j];
        }
        float v = (db + 60.0f) / 60.0f;          // -60 dB apagado, 0 dB a tope
        v = v < 0.0f ? 0.0f : (v > 1.0f ? 1.0f : v);
        v = 0.04f + 0.96f * v * v;               // al cuadrado: más contraste, nunca negro
        const float t = NEOPIXEL_CANTIDAD > 1 ? (float)i / (NEOPIXEL_CANTIDAD - 1) : 0.0f;
        static const float g0[3] = {255, 122, 61}, g1[3] = {61, 220, 132}, g2[3] = {51, 181, 255};
        uint8_t c[3];
        for (int q = 0; q < 3; ++q) {
          const float a = t < 0.5f ? g0[q] : g1[q], bb = t < 0.5f ? g1[q] : g2[q];
          const float k = t < 0.5f ? t * 2.0f : (t - 0.5f) * 2.0f;
          c[q] = (uint8_t)((a + (bb - a) * k) * v + 0.5f);
        }
        leds.setPixelColor(i, leds.Color(c[0], c[1], c[2]));
      }
      break;
    }
    default: {
      // NIVELES: vúmetro por banda (2026-11-30). Con solo cuatro píxeles por banda, una
      // barra de encendido/apagado salta en cuatro escalones y se ve muerta, así que:
      //   - el píxel de la punta se enciende a BRILLO PARCIAL según la fracción que le
      //     toca, de modo que la barra se desplaza de forma continua;
      //   - el color va del tono de la banda abajo hacia blanco arriba, que lee como
      //     intensidad y no como otra banda;
      //   - un PUNTO DE PICO blanco tenue marca el máximo reciente y baja despacio;
      //   - si hay recorte, la punta de las tres bandas se pone roja.
      static const uint8_t base[enlace_cyd::BANDAS][3] = {
          {255, 122, 61}, {61, 220, 132}, {51, 181, 255}};
      for (int b = 0; b < enlace_cyd::BANDAS; ++b) {
        const float barra = nivel_norm(nivel_mv[b]) * POR_BANDA;
        const float barra_pico = nivel_norm(pico_mv[b]) * POR_BANDA;
        const int j_pico = (int)barra_pico;
        for (int j = 0; j < POR_BANDA; ++j) {
          const int i = b * POR_BANDA + j;
          if (i >= NEOPIXEL_CANTIDAD) break;
          float f = barra - (float)j;            // relleno fraccionario de este píxel
          f = f < 0.0f ? 0.0f : (f > 1.0f ? 1.0f : f);
          const float k = POR_BANDA > 1 ? (float)j / (POR_BANDA - 1) : 0.0f;
          uint8_t c[3];
          for (int q = 0; q < 3; ++q) {
            const float v = base[b][q] + (255.0f - base[b][q]) * k * 0.65f;
            c[q] = (uint8_t)(v * f + 0.5f);
          }
          // brasa de fondo: los píxeles apagados nunca quedan negros del todo, así la
          // tira siempre está viva en vez de parecer rota entre golpe y golpe
          if (f < 0.04f)
            for (int q = 0; q < 3; ++q) c[q] = (uint8_t)(base[b][q] * 0.05f);
          // destello de ataque: un golpe fuerte blanquea la banda entera un instante
          if (destello[b] > 0.01f)
            for (int q = 0; q < 3; ++q)
              c[q] = (uint8_t)(c[q] + (255 - c[q]) * destello[b] * 0.85f);
          if (recorte_tira && j == POR_BANDA - 1) { c[0] = 255; c[1] = 0; c[2] = 0; }
          else if (j == j_pico && barra_pico > barra + 0.2f) { c[0] = c[1] = c[2] = 80; }
          leds.setPixelColor(i, leds.Color(c[0], c[1], c[2]));
        }
      }
    }
  }
  leds.show();
}

// Difunde el estado vigente de las luces hacia la pantalla. Hace falta porque desde el
// 2026-11-30 el mando también puede venir de la página web, y sin esto la vista LUCES de
// la pantalla se quedaría mostrando su propio estado, ya obsoleto.
static void difundir_luces() {
  char linea[enlace_cyd::LINEA_MAX];
  const int n = enlace_cyd::componer_luces(luces, linea, sizeof linea);
  if (n <= 0) return;
  if (espnow_listo && n - 1 <= ESP_NOW_MAX_DATA_LEN)
    esp_now_send(DIFUSION, (const uint8_t*)linea, n - 1);  // sin el salto de línea
  Serial2.write((const uint8_t*)linea, n);
}

// GET /luces                                   -> estado actual en JSON
// GET /luces?on=1&modo=2&brillo=64&r=255&g=0&b=0 -> además lo aplica y lo difunde
// Los parámetros son todos opcionales: solo se toca lo que venga en la consulta.
static void responder_luces() {
  const auto acotado = [](const String& s, long lo, long hi) {
    const long v = s.toInt();
    return (uint8_t)(v < lo ? lo : (v > hi ? hi : v));
  };
  bool cambio = false;
  if (servidor.hasArg("test")) {
    prueba_tira = servidor.arg("test").toInt() != 0;
    cambio = true;
  } else if (servidor.hasArg("on") || servidor.hasArg("modo") || servidor.hasArg("r") ||
             servidor.hasArg("g") || servidor.hasArg("b")) {
    prueba_tira = false;  // cualquier mando real cierra la prueba; el brillo no
  }
  if (servidor.hasArg("on")) {
    luces.encendido = acotado(servidor.arg("on"), 0, 1) != 0;
    cambio = true;
  }
  if (servidor.hasArg("modo")) {
    luces.modo = acotado(servidor.arg("modo"), 0, enlace_cyd::LUCES_FIJO);
    cambio = true;
  }
  if (servidor.hasArg("brillo")) { luces.brillo = acotado(servidor.arg("brillo"), 0, 255); cambio = true; }
  if (servidor.hasArg("r"))      { luces.r = acotado(servidor.arg("r"), 0, 255); cambio = true; }
  if (servidor.hasArg("g"))      { luces.g = acotado(servidor.arg("g"), 0, 255); cambio = true; }
  if (servidor.hasArg("b"))      { luces.b = acotado(servidor.arg("b"), 0, 255); cambio = true; }

  if (cambio) {
    aplicar_luces();
    difundir_luces();
  }
  String j = "{\"test\":";
  j += prueba_tira ? "true" : "false";
  j += ",\"on\":";
  j += luces.encendido ? "true" : "false";
  j += ",\"modo\":" + String(luces.modo) + ",\"brillo\":" + String(luces.brillo) +
       ",\"r\":" + String(luces.r) + ",\"g\":" + String(luces.g) + ",\"b\":" + String(luces.b) + "}";
  servidor.send(200, "application/json", j);
}

static void transmitir(const Medida& m) {
  enlace_cyd::Trama t;
  for (int b = 0; b < 3; ++b) {
    t.banda_mv[b] = m.banda_mv[b];
    t.banda_db[b] = dsp::nivel_db(m.banda_mv[b]);
  }
  for (int j = 0; j < dsp::BARRAS; ++j) t.barras_db[j] = m.esp.barras_db[j];
  t.recorte = m.esp.recorte || m.banda_mv[0] > 800 || m.banda_mv[1] > 800 || m.banda_mv[2] > 800;
  char linea[enlace_cyd::LINEA_MAX];
  const int n = enlace_cyd::componer(t, linea, sizeof linea);
  if (n <= 0) return;
  // ESP-NOW: la línea sin el '\n' final (~230 bytes) cabe en una trama de 250.
  if (espnow_listo && n - 1 <= ESP_NOW_MAX_DATA_LEN)
    esp_now_send(DIFUSION, (const uint8_t*)linea, n - 1);
  // UART2: respaldo cableado, siempre se envía también.
  Serial2.write((const uint8_t*)linea, n);
}
#else
// ---------------------------------------------------------------- pantalla
static interfaz::Franja franja(34);
static interfaz::Datos datos;
static dsp::Retencion ret_banda[3], ret_barra[dsp::BARRAS];
static int vista = interfaz::BANDAS;
static uint32_t recorte_hasta = 0;

static void mostrar(interfaz::Vista v) {
  for (int y0 = 0; y0 < ALTO; y0 += franja.alto()) {
    franja.origen(y0);
    interfaz::dibujar(franja, v, datos);
    tft.drawRGBBitmap(0, y0, franja.getBuffer(), ANCHO, franja.alto());
  }
}
#endif

void setup() {
  Serial.begin(115200);
  pinMode(PIN_BOTON, INPUT_PULLUP);

  adc1_config_width(ADC_WIDTH_BIT_12);
  adc1_config_channel_atten(CH_VREF, ADC_ATTEN_DB_12);
  adc1_config_channel_atten(CH_FFT, ADC_ATTEN_DB_12);
  for (auto ch : CH_BANDA) adc1_config_channel_atten(ch, ADC_ATTEN_DB_12);
  esp_adc_cal_characterize(ADC_UNIT_1, ADC_ATTEN_DB_12, ADC_WIDTH_BIT_12, 1100, &cal);

#ifdef PLACA_E5CYD
  // UART2 hacia la pantalla CYD de la tapa (PROPUESTA: aún sin esquemático, ver enlace_cyd.h).
  Serial2.begin(enlace_cyd::BAUDIOS, SERIAL_8N1, PIN_CYD_RX, PIN_CYD_TX);
#else
  SPI.begin(TFT_SCK, TFT_MISO, TFT_MOSI, TFT_CS);
  pinMode(TFT_BL, OUTPUT);
  digitalWrite(TFT_BL, LOW);
  tft.init(170, 320);  // La biblioteca aplica el offset de 35 columnas del ST7789.
  tft.setSPISpeed(TFT_SPI_HZ);
  tft.setRotation(1); // horizontal: 320 × 170
  digitalWrite(TFT_BL, HIGH);
#endif
  leds.begin();
  leds.setBrightness(NEOPIXEL_BRILLO);
  for (int i = 0; i < NEOPIXEL_CANTIDAD; ++i) {
    const uint32_t color[] = {leds.Color(255, 122, 61), leds.Color(61, 220, 132), leds.Color(51, 181, 255)};
    leds.setPixelColor(i, color[i / 4]);
  }
  leds.show(); // Luz fija tenue: no transmitir tramas durante cada bloque de ADC.
#ifndef PLACA_E5CYD
  datos.version = FW_VERSION;
  datos.ip = "192.168.4.1";
  mostrar(interfaz::ARRANQUE);
#endif

  WiFi.mode(WIFI_AP);
#ifdef PLACA_E5CYD
  // canal fijo: la difusión ESP-NOW hacia la pantalla sale por este mismo canal
  WiFi.softAP(WIFI_SSID, WIFI_CLAVE, CANAL_WIFI);
  iniciar_espnow();
#else
  datos.wifi = WiFi.softAP(WIFI_SSID, WIFI_CLAVE);
#endif
  servidor.on("/", [] { servidor.send_P(200, "text/html", PAGINA_WEB); });
  servidor.on("/datos", responder_datos);
#ifdef PLACA_E5CYD
  // Mando de luces desde la web, en paralelo al táctil de la pantalla. En las variantes
  // sin pantalla CYD la ruta no existe y la página esconde el panel al recibir el 404.
  servidor.on("/luces", responder_luces);
#endif
  servidor.begin();
  Serial.printf("Ecualizador %s. Wi-Fi \"%s\", http://%s\n", FW_VERSION, WIFI_SSID,
                WiFi.softAPIP().toString().c_str());

  xTaskCreatePinnedToCore(adquisicion, "adquisicion", 8192, nullptr, 2, nullptr, 0);
  delay(1500);
}

void loop() {
  static uint32_t ultimo_n = 0;
#ifdef PLACA_E5CYD
  // mando de luces de la pantalla: se atiende en cada vuelta (también cuando no hay
  // bloque nuevo); el ARCOIRIS se redibuja ~20 veces por segundo
  static uint32_t t_luces = 0, t_refresco = 0;
  const bool luces_nuevas = recibir_luces();
  const bool animar = luces.encendido && luces.modo == enlace_cyd::LUCES_ARCOIRIS &&
                      millis() - t_luces > 50;
  // Refresco lento (2026-11-30). Antes la tira solo recibía una trama en setup(), así que
  // si se alimentaba DESPUÉS del ESP32 —el caso normal al depurar, y obligatorio con la
  // tira de 12 V que lleva fuente aparte— se quedaba apagada para siempre. Una trama por
  // segundo dura ~360 us: un 0,04 % del tiempo, sin efecto sobre los bloques de ADC, y de
  // paso deja señal periódica que sondear en LED_DATA.
  const bool refresco = millis() - t_refresco > 1000;
  if (luces_nuevas || animar || refresco) {
    t_luces = millis();
    t_refresco = millis();
    aplicar_luces();
  }
#else
  static uint32_t t_ant = millis(), t_boton = 0;
  static bool boton_ant = true;

  // pulsador con antirrebote: cada pulsación pasa a la siguiente vista
  const bool boton = digitalRead(PIN_BOTON);
  if (!boton && boton_ant && millis() - t_boton > 200) {
    vista = (vista + 1) % interfaz::NUM_VISTAS;
    t_boton = millis();
  }
  boton_ant = boton;
#endif

  servidor.handleClient();

  Medida m;
  portENTER_CRITICAL(&candado);
  m = ultima;
  portEXIT_CRITICAL(&candado);
  if (m.n == ultimo_n) {
    delay(2);
    return;
  }
  ultimo_n = m.n;

#ifdef PLACA_E5CYD
  // una trama por bloque nuevo hacia la pantalla CYD (niveles instantáneos; si el receptor
  // quiere retención de picos, la calcula él)
  transmitir(m);

  // La tira sigue el audio en el modo NIVELES. El pico sube al instante y cae suave (~0,5 s
  // hasta la décima parte, a los 19,5 bloques por segundo del DSP) para que la barra no
  // parpadee. Se redibuja solo con cada bloque nuevo, no en cada vuelta del bucle.
  for (int b = 0; b < enlace_cyd::BANDAS; ++b) {
    const float v = m.banda_mv[b];
    nivel_mv[b] = v > nivel_mv[b] ? v : nivel_mv[b] * 0.80f;  // barra: cae en ~0,5 s
    pico_mv[b] = v > pico_mv[b] ? v : pico_mv[b] * 0.97f;     // punto de pico: ~1,5 s
    // Destello de ataque: salto grande respecto al bloque anterior = golpe. Sube de
    // inmediato y se apaga en unos tres bloques (~150 ms), que es lo que dura un acento.
    const float n = nivel_norm(v);
    if (n - previo[b] > 0.16f) destello[b] = 1.0f;
    else destello[b] = destello[b] > 0.34f ? destello[b] - 0.34f : 0.0f;
    previo[b] = n;
  }
  for (int j = 0; j < enlace_cyd::BARRAS; ++j) barras_tira[j] = m.esp.barras_db[j];
  recorte_tira = m.esp.recorte;
  if (!prueba_tira && luces.encendido &&
      (luces.modo == enlace_cyd::LUCES_NIVELES || luces.modo == enlace_cyd::LUCES_ESPECTRO))
    aplicar_luces();
#else
  const uint32_t ahora = millis();
  const float dt = (ahora - t_ant) / 1000.0f;
  t_ant = ahora;
  for (int b = 0; b < 3; ++b) {
    datos.banda_mv[b] = m.banda_mv[b];
    datos.banda_db[b] = dsp::nivel_db(m.banda_mv[b]);
    datos.banda_pico_db[b] = ret_banda[b].actualizar(datos.banda_db[b], dt);
  }
  datos.esp = m.esp;
  for (int j = 0; j < dsp::BARRAS; ++j) datos.barras_pico_db[j] = ret_barra[j].actualizar(m.esp.barras_db[j], dt);
  memcpy(datos.onda_v, m.onda_v, sizeof datos.onda_v);
  // el aviso de recorte (o una banda sobre 0,8 V) se mantiene un segundo
  if (m.esp.recorte || m.banda_mv[0] > 800 || m.banda_mv[1] > 800 || m.banda_mv[2] > 800) recorte_hasta = ahora + 1000;
  datos.recorte = ahora < recorte_hasta;
  datos.clientes = WiFi.softAPgetStationNum();

  mostrar((interfaz::Vista)vista);
#endif
}
