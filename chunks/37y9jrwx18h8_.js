<html lang="nl">
    <head>
        <meta charset="utf-8">
        <meta name="viewport"
              content="width=device-width">
        <link rel="preload"
              as="image"
              href="https://media.hifi.lu/static/logo/hifi/logo_nl.svg">
        <!-- Link below is for styling with bootstrap -->
        <link rel="stylesheet"
              href="https://cdn.jsdelivr.net/npm/bootstrap@4.3.1/dist/css/bootstrap.min.css"
              integrity="sha384-ggOyR0iXCbMQv3Xipma34MD+dH/1fQ784/j6cY/iJTQUOhcWr7x9JvoRxT2MZw1T"
              crossorigin="anonymous">

        <style type="text/css">
            body {
                -webkit-font-smoothing: antialiased;
            }


            h1 {
                color: rgb(0, 0, 0);
                font-size: 1.75rem;
                font-weight: bold;
                margin-bottom: 1rem;
                text-align: center;
            }

            p {
                color: rgb(0, 0, 0);
                font-size: 1rem;
                font-weight: normal;
                margin-bottom: 1rem;
                text-align: center;
            }

            .header-container-wrapper {
                background-color: rgb(51, 51, 51);
                border-bottom: 1px solid rgb(235, 235, 235);
            }

            .header-main-bar {
                padding-top: 0.75rem;
                padding-bottom: 0.75rem;
                padding-left: 0.75rem;
                min-height: 55px;
            }

            .header-main-bar-content {
                display: flex;
                -webkit-box-align: center;
                align-items: center;
                height: 100%;
                gap: 1.5rem;
            }

            .header-shop-logo-wrapper {
                width: 140px;
                height: 100%;
                min-height: 2.5rem;
                position: relative;
                display: block;
            }

            .header-shop-logo {
                position: absolute;
                top: 0;
                left: 0;
                bottom: 0;
                right: 0;
                box-sizing: border-box;
                padding: 0;
                border: none;
                margin: auto;
                display: block;
                width: 0;
                height: 0;
                min-width: 100%;
                max-width: 100%;
                min-height: 100%;
                max-height: 100%;
                object-fit: contain;
                object-position: left center;
            }

            .empty-bar {
                background-color: rgb(51, 51, 51);
                padding: 1rem 0rem;
            }

            .footer {
                display: flex;
                flex-direction: column;
                gap: 2rem;
                border-top: 1px solid rgb(235, 235, 235);
                color: rgb(153, 153, 153);
                font-weight: no;
            }

            .footer-content-wrapper {
                display: flex;
                -webkit-box-pack: justify;
                justify-content: space-between;
                max-width: 100%;
            }

            .status-page {
                position: relative;
                height: 55vh;
            }

            .error-image {
                position: absolute;
                inset: 0px;
                box-sizing: border-box;
                padding: 0px;
                border: none;
                margin: auto;
                display: block;
                width: 0px;
                height: 0px;
                min-width: 100%;
                max-width: 100%;
                min-height: 100%;
                max-height: 100%;
                object-fit: contain;
                object-position: center center;
            }

            .body-content {
                padding-bottom: 2rem;
                padding-top: 6rem;
                display: block;
            }

            .error-messages-wrapper {
                display: flex;
                flex-direction: column;
                gap: 4rem;
                font-family: "PT Sans", sans-serif;
            }


            @media (max-width: 768px) {
                .footer-copyright-label {
                    margin-top: 1.5rem;
                }

                .footer-content-wrapper {
                    flex-direction: column;
                    max-width: 100%;
                    text-align: center;
                    justify-content: center;
                }
            }
        </style>
    </head>

    <header>
        <div class="header-container-wrapper">
            <div class="container">
                <div class="row">
                    <div class="header-main-bar">
                        <div id="header-main-bar-content">
                            <div class="header-shop-logo-wrapper">
                                <img alt="shop-logo"
                                     src="https://media.hifi.lu/static/logo/hifi/logo_fr.svg"
                                     class="header-shop-logo" />
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
        <div class="empty-bar"></div>
    </header>

    <body>
        <div class="body-content">
            <div class="container">
                <div class="row">
                    <div class="col-12 col-md-6">
                        <div class="error-messages-wrapper">
                            <div>
                                <h1>Désolé, notre site internet est temporairement indisponible</h1>
                                <p>Nous procédons à d'importantes mises à jour de notre site web.
                                    Nous travaillons aussi vite que possible, alors n'oubliez pas de revenir
                                    un peu plus tard!
                                </p>
                            </div>
                            <div>
                                <h1>Entschuldigung, unsere Website ist vorübergehend nicht verfügbar</h1>
                                <p>Wir nehmen einige wichtige Aktualisierungen an unserer Website vor. Wir arbeiten so
                                    schnell wie möglich, versuchen Sie also, zu einem späteren Zeitpunkt wiederzukommen!
                                </p>
                            </div>
                            <div>
                                <h1>Sorry, our website is temporarily unavailable</h1>
                                <p>We are in the process of making important updates to our website. We're working as
                                    fast as we can, so be sure to check back a little later!
                                </p>
                            </div>
                        </div>
                    </div>
                    <div class="col-12 col-md-6">
                        <div class="status-page"> <span class="error-image-wrapper"><img alt="error_500"
                                     src="https://media.hifi.lu/sys-master/cmsContent/9235938607134/1440x1440.500page.webp"
                                     class="error-image" /></div>
                    </div>
                </div>
            </div>
        </div>
    </body>
    <footer class="footer">
        <div class="empty-bar"></div>
        <div class="container">
            <div class="row">
                <div class="col-12">
                    <div class="footer-content-wrapper">
                        <span>SA HIFI international - 2 Rue Läiteschbaach, 5324 Contern, G-D de Luxembourg - 00 128
                            297/101</span>
                        <span>TVA LU 190.388.17</span>
                        <span id="copyright"
                              class="footer-copyright-label">
                            Copyright
                            <script>document.getElementById('copyright').appendChild(document.createTextNode(new Date().getFullYear()))</script>
                        </span>
                    </div>
                </div>
            </div>
        </div>
    </footer>
</html>