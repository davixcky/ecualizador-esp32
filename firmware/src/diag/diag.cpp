// Diagnóstico de pines del montaje E.5 · ESP32 DevKit V1 de 30 pines.
//
// Sirve para averiguar DÓNDE está conectado algo cuando el cableado de la tarjeta
// perforada no coincide con el mapa del firmware (config.h). No toca la tira NeoPixel
// ni el enlace con la pantalla: solo lee entradas y mueve salidas de una en una.
//
//   pio run -e diag -t upload && pio device monitor
//
// Comandos (escribir la letra en el monitor serie y pulsar Enter):
//
//   a   ADC: lee las seis entradas de ADC1 en milivoltios, unas 2 veces por segundo.
//       Sirve para confirmar que VREF y los cuatro detectores llegan donde cree el
//       firmware. En reposo los cinco asignados deben rondar los 1650 mV.
//
//   w   CAMINANTE: toma un GPIO a la vez y lo ALTERNA alto/bajo durante 1,5 s.
//       Para encontrar a qué pin quedó soldado algo: deja el multímetro en el
//       destino (por ejemplo U6 pin 2) y busca el anuncio en el que la lectura
//       SE MUEVE. Alterna en vez de quedarse en alto porque un nodo que ya
//       reposa arriba por pull-up no mostraría ningún cambio.
//
//   p   PULL-UP: pone todos los candidatos como entrada con resistencia a 3,3 V y
//       lista los que leen BAJO, es decir, los que están cortocircuitados a masa.
//
//   s   Parar: deja todos los pines como entrada de alta impedancia.
//
// El mapa esperado es el de firmware/include/config.h, variante PLACA_E5CYD.

#include <Arduino.h>

// --------------------------------------------------------------------- entradas ADC1
// Las seis de ADC1 que expone el DevKit V1 de 30 pines. 34-39 son de solo entrada.
struct EntradaADC {
  uint8_t gpio;
  const char* etiqueta;   // nombre del encabezado
  const char* esperado;   // función en el mapa e5cyd
};

static const EntradaADC ADCS[] = {
  {36, "GPIO36 (VP)", "ADC_M  detector de medios"},
  {39, "GPIO39 (VN)", "ADC_G  detector de graves"},
  {34, "GPIO34     ", "ADC_FFT salida ecualizada"},
  {35, "GPIO35     ", "VREF   referencia 1,65 V"},
  {32, "GPIO32     ", "ADC_A  detector de agudos"},
  {33, "GPIO33     ", "(libre en e5cyd)"},
};
static const int N_ADC = sizeof ADCS / sizeof ADCS[0];

// --------------------------------------------------------------- candidatos de salida
// Todo lo que el DevKit V1 de 30 pines puede manejar como salida. Quedan fuera:
//   - GPIO1 y GPIO3, que son el UART0 del monitor serie;
//   - GPIO6 a GPIO11, que van al flash;
//   - GPIO34 a GPIO39, que son de solo entrada;
//   - GPIO12, que es strapping del flash y conviene no forzar.
static const uint8_t SALIDAS[] = {
  2, 4, 5, 13, 14, 15, 16, 17, 18, 19, 21, 22, 23, 25, 26, 27, 32, 33,
};
static const int N_SALIDAS = sizeof SALIDAS / sizeof SALIDAS[0];

static char modo = 's';
static int paso = 0;
static uint32_t t_paso = 0;
static bool nivel_alto = false;

static void soltar_todo() {
  for (int i = 0; i < N_SALIDAS; ++i) {
    digitalWrite(SALIDAS[i], LOW);
    pinMode(SALIDAS[i], INPUT);
  }
}

static void ayuda() {
  Serial.println();
  Serial.println("=== Diagnostico de pines E.5 ===============================");
  Serial.println("  a  leer los ADC1 en mV          w  caminante de salidas");
  Serial.println("  p  buscar pines a masa          s  parar (todo entrada)");
  Serial.println("============================================================");
}

void setup() {
  Serial.begin(115200);
  delay(300);
  analogReadResolution(12);
  for (int i = 0; i < N_ADC; ++i) analogSetPinAttenuation(ADCS[i].gpio, ADC_11db);
  soltar_todo();
  Serial.println();
  Serial.println("Diagnostico de pines · ecualizador E.5 · DevKit V1 de 30 pines");
  Serial.println("Nada de esto maneja la tira ni la pantalla: es seguro dejarlo corriendo.");
  ayuda();
}

// --------------------------------------------------------------------------- modos
static void modo_adc() {
  Serial.println("-- ADC1 ----------------------------------------------------");
  for (int i = 0; i < N_ADC; ++i) {
    const uint32_t mv = analogReadMilliVolts(ADCS[i].gpio);
    // En reposo todo lo asignado debe rondar VREF. Marcamos lo que se sale.
    const bool asignado = ADCS[i].gpio != 33;
    const char* nota = "";
    if (asignado) {
      if (mv < 1450) nota = "  <-- BAJO";
      else if (mv > 1850) nota = "  <-- ALTO";
    }
    Serial.printf("  %s  %5u mV   %s%s\n", ADCS[i].etiqueta, (unsigned)mv,
                  ADCS[i].esperado, nota);
  }
  Serial.println("   (en reposo, sin senal, los cinco asignados ~1650 mV)");
}

// El pin se ALTERNA alto/bajo, no se deja fijo en alto: un nodo que ya reposa arriba por
// pull-up interno (GPIO15 es el caso: así se perdió una tarde buscando LED_DATA) no
// mostraría ningún cambio si solo se pusiera en alto. Alternando, el pin correcto es el
// único cuya lectura SE MUEVE, reposara donde reposara.
static void modo_caminante() {
  if (millis() - t_paso < 750) return;
  t_paso = millis();

  const uint8_t g = SALIDAS[paso];

  if (!nivel_alto) {  // primera mitad del paso: tomar el pin y ponerlo alto
    const int previo = (paso + N_SALIDAS - 1) % N_SALIDAS;
    digitalWrite(SALIDAS[previo], LOW);
    pinMode(SALIDAS[previo], INPUT);
    pinMode(g, OUTPUT);
    digitalWrite(g, HIGH);
    Serial.printf("  CAMINANTE -> GPIO%-2u alternando 3,3 V / 0 V   [%d/%d]\n",
                  (unsigned)g, paso + 1, N_SALIDAS);
    if (g == 15) Serial.println("     ^ este es el LED_DATA del mapa e5cyd (config.h)");
    nivel_alto = true;
    return;
  }

  digitalWrite(g, LOW);  // segunda mitad: bajo, y al siguiente pin
  nivel_alto = false;
  paso = (paso + 1) % N_SALIDAS;
  if (paso == 0) Serial.println("  -- vuelta completa, repitiendo --");
}

static void modo_pullup() {
  Serial.println("-- pines en BAJO con pull-up interno (cortocircuitados a masa) --");
  int bajos = 0;
  for (int i = 0; i < N_SALIDAS; ++i) {
    pinMode(SALIDAS[i], INPUT_PULLUP);
  }
  delay(20);
  for (int i = 0; i < N_SALIDAS; ++i) {
    if (digitalRead(SALIDAS[i]) == LOW) {
      Serial.printf("  GPIO%-2u esta en BAJO\n", (unsigned)SALIDAS[i]);
      ++bajos;
    }
  }
  if (bajos == 0) Serial.println("  ninguno: todos suben, no hay cortos a masa");
  Serial.println("   (GPIO34-39 no tienen pull-up interno y no aparecen aqui)");
  soltar_todo();
  modo = 's';
}

void loop() {
  while (Serial.available() > 0) {
    const char c = (char)Serial.read();
    if (c == 'a' || c == 'w' || c == 'p' || c == 's') {
      soltar_todo();
      modo = c;
      paso = 0;
      t_paso = 0;
      nivel_alto = false;
      Serial.println();
      if (c == 'a') Serial.println(">> modo ADC");
      if (c == 'w') Serial.println(">> modo CAMINANTE: pon el multimetro en U6 pin 2;\n   el pin correcto es el unico cuya lectura SE MUEVE");
      if (c == 'p') Serial.println(">> buscando pines a masa");
      if (c == 's') { Serial.println(">> parado: todos los pines en entrada"); ayuda(); }
    }
  }

  switch (modo) {
    case 'a': modo_adc();      delay(500); break;
    case 'w': modo_caminante();              break;
    case 'p': modo_pullup();                 break;
    default:  delay(50);                     break;
  }
}
