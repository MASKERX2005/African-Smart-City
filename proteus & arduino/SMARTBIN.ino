/*
  Smart Bin - Poubelle intelligente - Proteus
  Arduino Uno + HC-SR04 + FC-51 + Servo + LED + Buzzer

  - HC-SR04 : detecte la main -> le servo ouvre le couvercle
  - FC-51   : detecte poubelle pleine -> LED + buzzer
*/

#include <Servo.h>

const int FC51_PIN = A0;     // FC-51 (OUT)
const int ECHO_PIN = A1;     // HC-SR04 (ECHO)
const int TRIG_PIN = A2;     // HC-SR04 (TRIG)
const int SERVO_PIN = 9;     // Servo (signal)
const int LED_PIN = 8;       // LED rouge (via R1 220 ohms)
const int BUZZER_PIN = 7;    // Buzzer (+)

const float SEUIL_DISTANCE = 20.0;          // distance de detection de la main (cm)
const int ANGLE_OUVERT = 90;                // couvercle ouvert
const int ANGLE_FERME = 0;                  // couvercle ferme
const unsigned long DUREE_OUVERT = 3000;    // temps avant fermeture (ms)

// Le FC-51 met sa sortie a LOW quand il detecte un obstacle
const int FC51_OBSTACLE = LOW;

Servo couvercle;
bool couvercleOuvert = false;
unsigned long tempsDerniereMain = 0;

void setup() {
  Serial.begin(9600);

  pinMode(FC51_PIN, INPUT);
  pinMode(TRIG_PIN, OUTPUT);
  pinMode(ECHO_PIN, INPUT);
  pinMode(LED_PIN, OUTPUT);
  pinMode(BUZZER_PIN, OUTPUT);

  digitalWrite(TRIG_PIN, LOW);
  digitalWrite(LED_PIN, LOW);
  digitalWrite(BUZZER_PIN, LOW);

  couvercle.attach(SERVO_PIN);
  couvercle.write(ANGLE_FERME);

  Serial.println("Smart Bin active");
}

float lireDistance() {
  digitalWrite(TRIG_PIN, LOW);
  delayMicroseconds(2);

  digitalWrite(TRIG_PIN, HIGH);
  delayMicroseconds(10);
  digitalWrite(TRIG_PIN, LOW);

  unsigned long duree = pulseIn(ECHO_PIN, HIGH, 30000);

  if (duree == 0) {
    return -1.0;
  }

  return duree * 0.0343 / 2.0;
}

void loop() {
  int pleine = (digitalRead(FC51_PIN) == FC51_OBSTACLE);
  float distance = lireDistance();

  Serial.print("Poubelle pleine : ");
  Serial.print(pleine);
  Serial.print(" | Distance : ");
  Serial.print(distance);
  Serial.println(" cm");

  // --- Gestion du couvercle (detection de la main) ---
  if (distance > 0 && distance <= SEUIL_DISTANCE) {
    tempsDerniereMain = millis();

    if (!couvercleOuvert) {
      couvercle.write(ANGLE_OUVERT);
      couvercleOuvert = true;
      Serial.println("Main detectee : couvercle ouvert");
    }
  } else if (couvercleOuvert && (millis() - tempsDerniereMain >= DUREE_OUVERT)) {
    couvercle.write(ANGLE_FERME);
    couvercleOuvert = false;
    Serial.println("Couvercle ferme");
  }

  // --- Alerte poubelle pleine ---
  if (pleine) {
    digitalWrite(LED_PIN, HIGH);
    tone(BUZZER_PIN, 2000);

    Serial.println("ALERTE : Poubelle pleine !");

  } else {
    digitalWrite(LED_PIN, LOW);
    noTone(BUZZER_PIN);
  }

  delay(200);
}