
// ======================================
// MENU LATERAL RESPONSIVO
// ======================================

const menuToggle = document.getElementById("menuToggle");

const sidebarOverlay =
    document.getElementById("sidebarOverlay");

const telaPequena = window.matchMedia(
    "(max-width: 991px)"
);

// Atualiza a informação de acessibilidade
function atualizarMenu() {

    const aberto = telaPequena.matches
        ? document.body.classList.contains("sidebar-open")
        : !document.body.classList.contains("sidebar-collapsed");

    if (menuToggle) {

        menuToggle.setAttribute(
            "aria-expanded",
            String(aberto)
        );

    }

}

// Evento de clique no botão do menu
if (menuToggle) {

    menuToggle.addEventListener("click", function () {

        if (telaPequena.matches) {

            document.body.classList.toggle("sidebar-open");

        } else {

            document.body.classList.toggle("sidebar-collapsed");

        }

        atualizarMenu();

    });

}

// Fecha o menu ao clicar fora
if (sidebarOverlay) {

    sidebarOverlay.addEventListener("click", function () {

        document.body.classList.remove("sidebar-open");

        atualizarMenu();

    });

}

// Fecha o menu móvel com a tecla ESC
document.addEventListener("keydown", function (evento) {

    if (evento.key === "Escape") {

        document.body.classList.remove("sidebar-open");

        atualizarMenu();

    }

});

// Ajusta o menu quando a tela muda de tamanho
telaPequena.addEventListener("change", function () {

    document.body.classList.remove("sidebar-open");

    document.body.classList.remove("sidebar-collapsed");

    atualizarMenu();

});

atualizarMenu();


// ======================================
// MOSTRAR E OCULTAR SENHA
// ======================================

const toggleSenha =
    document.getElementById("toggleSenha");

const campoSenha =
    document.getElementById("senha");

const iconeSenha =
    document.getElementById("iconeSenha");

if (toggleSenha && campoSenha && iconeSenha) {

    toggleSenha.addEventListener("click", function () {

        if (campoSenha.type === "password") {

            campoSenha.type = "text";

            iconeSenha.className = "bi bi-eye-slash";

            toggleSenha.setAttribute(
                "aria-label",
                "Ocultar senha"
            );

            toggleSenha.setAttribute(
                "aria-pressed",
                "true"
            );

        } else {

            campoSenha.type = "password";

            iconeSenha.className = "bi bi-eye";

            toggleSenha.setAttribute(
                "aria-label",
                "Mostrar senha"
            );

            toggleSenha.setAttribute(
                "aria-pressed",
                "false"
            );

        }

    });

}


// ======================================
// CONFIRMAÇÕES PERSONALIZADAS
// ======================================

document.querySelectorAll(".form-confirmacao")
    .forEach(function (formulario) {

        formulario.addEventListener("submit", function (evento) {

            evento.preventDefault();

            const mensagem = formulario.dataset.mensagem
                || "Deseja realizar esta operação?";

            // Alternativa caso a biblioteca não carregue
            if (typeof Swal === "undefined") {

                if (window.confirm(mensagem)) {
                    HTMLFormElement.prototype.submit.call(formulario);
                }

                return;
            }

            Swal.fire({

                title: "Confirmação",

                text: mensagem,

                icon: "warning",

                showCancelButton: true,

                confirmButtonColor: "#004587",

                cancelButtonColor: "#64748B",

                confirmButtonText: "Sim, confirmar",

                cancelButtonText: "Cancelar",

                focusCancel: true

            }).then(function (resultado) {

                if (resultado.isConfirmed) {

                    HTMLFormElement.prototype.submit.call(formulario);

                }

            });

        });

    });

