FROM freqtradeorg/freqtrade:stable

USER root

WORKDIR /freqtrade

COPY . /freqtrade

RUN mkdir -p \
    /freqtrade/user_data/strategies \
    /freqtrade/user_data/logs \
    && chown -R ftuser:ftuser /freqtrade

USER ftuser

CMD ["python", "/freqtrade/main_okx.py"]
