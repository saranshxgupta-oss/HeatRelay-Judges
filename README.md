# HeatRelay
[Open the simulation](https://heatrelay.streamlit.app/)

This standalone judging copy contains the runnable app, source, synthetic datasets and local artwork. It excludes the development history.

## Try the rescue
Open Factory and compare Original, Disrupted and Rescued in Scenario A. A 30-minute delay removes 16.744 kWh of recovery. Allowing the wash preheat to move to noon restores that transfer. Try 15 minutes of flexibility to restore half.

Schedule opens Prediction Lab. Its linear regression model predicts production duration independently of thermal scheduling. All results are simulated.

## Local setup
Use Python 3.12 in a fresh virtual environment with internet available for initial installation.

    python -m pip install -r requirements.txt
    python -m streamlit run app.py --server.address=127.0.0.1
