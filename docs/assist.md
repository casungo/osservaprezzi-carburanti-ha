# Prezzi dei carburanti con Assist

Configura in Osservaprezzi le stazioni che vuoi confrontare e scegli l’italiano per Assist. La domanda «Qual è la benzina più economica aperta adesso?» cerca tra quelle stazioni e usa gli ultimi prezzi disponibili. Per conoscere le stazioni presenti in un comune puoi usare l’azione `osservaprezzi_carburanti.search_registry`, che consulta il registro MIMIT e restituisce anche i link per raggiungerle.

## Risposta vocale in Assist

Crea lo script **Benzina più economica aperta** e incolla questo YAML nell’editor dello script. Verifica che il suo ID entità sia `script.benzina_piu_economica_aperta`.

```yaml
alias: Benzina più economica aperta
sequence:
  - action: osservaprezzi_carburanti.compare_stations
    data:
      fuel_type: Benzina
      service_mode: self
      only_open: true
      exclude_stale: true
      sort_by: price
      limit: 1
    response_variable: confronto
  - variables:
      risposta:
        messaggio: >-
          {% if confronto.ranking %}
            {% set stazione = confronto.ranking[0] %}
            La benzina self più economica è da {{ stazione.station_name }},
            a {{ ('%.3f' | format(stazione.price)).replace('.', ',') }} euro al litro.
            {% if stazione.address %}La stazione si trova in {{ stazione.address }}.{% endif %}
          {% else %}
            Non ho trovato stazioni aperte con un prezzo disponibile per la benzina self.
          {% endif %}
  - stop: Risposta pronta
    response_variable: risposta
```

Crea un’automazione con un trigger **Frase** e la risposta di conversazione. Le frasi del trigger vanno inserite senza il punto interrogativo. Provala dicendo «Qual è la benzina più economica aperta adesso?». [Trigger Frase di Home Assistant](https://www.home-assistant.io/triggers/conversation/)

```yaml
alias: Assist - Prezzo della benzina
triggers:
  - trigger: conversation
    command:
      - Qual è la benzina più economica aperta adesso
      - Dove conviene fare benzina adesso
actions:
  - action: script.benzina_piu_economica_aperta
    response_variable: risposta
  - set_conversation_response: "{{ risposta.messaggio }}"
```

Per dare la stessa risposta con un agente conversazionale che può eseguire script, esponi a Assist lo script `script.benzina_piu_economica_aperta` e mantieni il nome in italiano. Puoi cambiare `fuel_type` in `Gasolio` e adattare la frase e il messaggio per il diesel.

## Annuncio su un altoparlante

Crea un secondo script e sostituisci `tts.piper` e `media_player.cucina` con le tue entità. Imposta la voce italiana nel motore TTS, quindi avvia lo script da un pulsante o da un’automazione. [Azione TTS di Home Assistant](https://www.home-assistant.io/integrations/tts/#action-speak)

```yaml
alias: Annuncia il prezzo della benzina in cucina
sequence:
  - action: script.benzina_piu_economica_aperta
    response_variable: risposta
  - action: tts.speak
    target:
      entity_id: tts.piper
    data:
      media_player_entity_id: media_player.cucina
      message: "{{ risposta.messaggio }}"
```
