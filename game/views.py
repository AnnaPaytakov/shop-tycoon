from django.http import HttpResponse


def home(request):
    return HttpResponse("От ларька до сети: скоро здесь будет игра.")
