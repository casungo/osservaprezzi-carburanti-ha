# Aggiornare alla v3.0

[🇬🇧 Read in English](./migration-v3.en.md)

## Aggiornare un’installazione esistente

1. Verifica di usare Home Assistant 2026.3 o successivo e crea un backup.
2. Aggiorna Osservaprezzi Carburanti da Marketplace o HACS e riavvia Home Assistant. Mantieni l’integrazione configurata per permettere a Home Assistant di migrarla.
3. Apri **Impostazioni → Dispositivi e servizi → Osservaprezzi Carburanti**. Le stazioni compaiono come sottovoci di un unico Hub. Usa **Configura stazione** per rivedere le impostazioni delle singole stazioni.

La migrazione conserva gli ID dei dispositivi delle stazioni, gli ID delle entità mantenute e il relativo storico di Recorder. I sensori del riepilogo di mercato passano al dispositivo dell’Hub e conservano i propri ID. Le pianificazioni, le soglie di obsolescenza e i filtri di monitoraggio diversi dai valori predefiniti della v3 restano impostazioni delle singole stazioni.

Puoi aggiornare direttamente anche dalla v1 se la voce esistente ha un ID stazione valido. Un orario di aggiornamento valido viene convertito in una pianificazione giornaliera se manca un’espressione cron.

## Conservare le statistiche dei prezzi del gas

I sensori di Metano, GNL, CNG e LNG ora usano `€/kg`. Home Assistant può segnalare il passaggio da `€/L` in **Impostazioni → Sistema → Riparazioni** per i sensori con statistiche a lungo termine.

1. Apri **Strumenti per sviluppatori → Statistiche** e seleziona **Risolvi il problema** per il sensore interessato.
2. Scegli la prima opzione, **Aggiorna l’unità dei valori storici senza convertirli**.
3. Ripeti per ogni sensore interessato e verifica che grafici, soglie e calcoli di rifornimento usino i chilogrammi.

I prezzi originali erano già al chilogrammo. Correggendo l’unità, mantieni i valori numerici e le statistiche a lungo termine.

## Aggiornare dashboard e automazioni

| Cosa verificare | Prima della v3 | Nella v3 |
| --- | --- | --- |
| Sensori del nome, dell’ID e del marchio | Sensori diagnostici separati | Usa `station_name` e `station_brand` sui sensori di prezzo o sul sensore Posizione. L’ID Osservaprezzi è il numero di serie del dispositivo della stazione. |
| Sensori della v1 rimossi | Indirizzo, orari, servizi, stato aperto/chiuso e servizi singoli | Leggi `station_address` sui sensori di prezzo o sul sensore Posizione. Usa il sensore binario **Aperta** con `today_schedule` e abilita i sensori binari dei servizi che ti servono. |
| Prossimo cambio orario | Stato testuale formattato, `next_change_time` e `minutes_until_change` | Leggi la data e l’ora dallo stato del sensore e il tipo di cambio da `change_type`. Quando lo stato è disponibile, usalo per calcolare il tempo rimanente. |
| Età del prezzo e metadati dei servizi | `price_age_minutes`, `service_id`, `service_name`, `service_icon` | Leggi `price_is_stale` o calcola l’età da `last_update`. Usa il nome, l’icona e lo stato del sensore binario del servizio. |
| Modalità di servizio | Attributo del carburante `is_self_service`, campo `is_self` nel confronto e negli eventi, parametro di confronto `servito` | Usa `service_mode: self` o `service_mode: served`. Il confronto accetta anche `any`. |
| Stima di rifornimento in `compare_stations` | `data.liters` | Usa `data.quantity` in litri o chilogrammi secondo l’unità del carburante (`unit`). |
| Origine in `compare_stations` e `search_registry` | `data.latitude` e `data.longitude`, oppure `data.zone` | Inserisci le coordinate in `data.location` o continua a usare `data.zone`. Per ordinare per distanza con `compare_stations` serve una di queste origini. |
| Selezione delle stazioni | L’aggiornamento accettava ID di dispositivi o entità in `data`. Il confronto includeva tutte le stazioni caricate. | Usa `target:` in entrambe le azioni per selezionare entità, dispositivi, aree, piani o etichette. L’aggiornamento accetta anche gli ID Osservaprezzi in `data.station_ids`. |
| ID nelle risposte delle azioni | Il confronto indicizzava `stations` per ID della voce di configurazione e riportava `entry_id` in `ranking`. Il tipo di `station_id` dipendeva dal contesto. | Il confronto indicizza `stations` per ID della sottovoce e riporta `subentry_id` in `ranking`. Tratta `station_id` come stringa nelle risposte delle azioni, negli eventi e negli attributi del riepilogo di mercato. Nei filtri YAML racchiudi gli ID tra virgolette, ad esempio `"37021"`. |
| Eventi di variazione del prezzo | `osservaprezzi_carburanti_price_changed` con `is_self` | Mantieni il nome dell’evento e usa `service_mode`. L’evento include anche `subentry_id`, `fuel_name` e `unit` e rispetta i filtri di monitoraggio della stazione. In alternativa usa l’entità **Variazione prezzo** (`price_up` o `price_down`) o i trigger del dispositivo. |
| Blueprint per automazioni | Il riepilogo della stazione più economica usava `liters`. L’avviso di calo del prezzo leggeva `is_self`. | Aggiorna entrambi i [file dei blueprint](../blueprints/automation/osservaprezzi_carburanti/). Nei riepiloghi esistenti sostituisci l’input `liters` con `quantity` e verifica i parametri di stazione e distanza. Imposta l’ID per limitare l’avviso a una stazione. Sono disponibili anche i blueprint per le variazioni di prezzo della stazione e per il riepilogo di mercato. |

Usa gli [esempi delle azioni nel README](../README.md#azioni-servizi) per aggiornare le chiamate e gli [esempi di dashboard](./dashboards.md) per sostituire le entità rimosse. Per eseguire le azioni `force_csv_update` e `clear_cache` servono i privilegi di amministratore di Home Assistant.

La soglia di obsolescenza predefinita è di 168 ore (7 giorni). Il riepilogo di mercato include anche i prezzi obsoleti. Per escluderli, attiva **Escludi i prezzi obsoleti dal riepilogo di mercato** nelle opzioni dell’Hub.
