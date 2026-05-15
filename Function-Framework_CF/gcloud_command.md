# Vedere gli account disponibili
gcloud auth list

# Passare a un account diverso (già autenticato)
gcloud config set account ACCOUNT_EMAIL

# Autenticare un nuovo account
gcloud auth login

# Vedere i progetti disponibili
gcloud projects list

# Cambiare progetto attivo
gcloud config set project PROJECT_ID

# Vedere la configurazione corrente (account + progetto attivi)
gcloud config list